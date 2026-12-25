import json
import os
import subprocess
import sys
from contextlib import closing
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import urlsplit

from grader.api_key import read_key, without_key
from grader.files import read_json
from grader.question import INSTRUCTIONS

# How many seconds a call can take before it counts as failed.
TIME_LIMIT = 120

# What the claude command shouldn't get from the environment. The first two would be used instead of the plan, and the
# level instead of --effort. The last two are for other servers, and nobody else should get them.
UNWANTED = [
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_EFFORT_LEVEL", "GRADER_API_KEY", "GRADER_GITHUB_TOKEN",
]

# Status 429 usually means that the provider is busy. With one of these in the error, there's no credit left.
NO_CREDIT = ["insufficient_quota", "credit_balance_exhausted", "spend_limit", "usage_limit", "API usage limits"]


class JudgeError(Exception):
    pass


class CallFailed(JudgeError):
    """The only error that's worth another try."""


class ClaudeJudge:
    """Asks the claude command, which uses the plan that the user is signed in with."""

    def __init__(self, model):
        self.model = model
        self.settings = {"effort": "medium"}

    def run(self, message):
        """Returns everything that the command prints, as a list of parts."""
        command = [
            "claude", "-p", "--model", self.model, "--effort", self.settings["effort"],
            "--system-prompt", INSTRUCTIONS,
            # Only --verbose shows which model wrote the answer.
            "--output-format", "json", "--verbose",
            # The user's settings, files, tools and servers could sway the judge.
            "--safe-mode", "--setting-sources", "", "--tools", "", "--disallowedTools", "mcp__*",
            "--strict-mcp-config", "--no-session-persistence",
        ]
        environment = os.environ | {
            # grade has its own retries.
            "CLAUDE_CODE_MAX_RETRIES": "0",
            # After a refusal, no other model should answer.
            "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1",
            # Without this, a comment with an @ and a path adds that file to the question.
            "CLAUDE_CODE_DISABLE_ATTACHMENTS": "1",
        }
        for name in UNWANTED:
            environment.pop(name, None)
        with TemporaryDirectory() as folder:
            try:
                done = subprocess.run(
                    command, input=message, capture_output=True, encoding="utf-8",
                    cwd=folder, env=environment, timeout=TIME_LIMIT,
                )
            except FileNotFoundError:
                raise JudgeError("The claude command isn't installed")
            except subprocess.TimeoutExpired:
                raise CallFailed(f"The call failed: no answer after {TIME_LIMIT} seconds")
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise CallFailed(f"The call failed: {done.stderr.strip()}")

    def ask(self, message):
        """Returns the reply, the model that wrote it, and what else to save. The reply is None after a refusal."""
        parts = self.run(message)
        result = parts[-1]
        if result.get("api_error") == "usage_limit_reached":
            raise JudgeError(result["result"])
        # After a first refusal, the command adds a note to the question and asks again, so an answer is no use either.
        if result.get("safety_stops"):
            return None, self.model, {}
        if result.get("is_error", True):
            raise CallFailed(f"The call failed: {result.get('result', 'no answer')}")
        # An empty reply has no assistant part, and an update could leave out the version.
        model = version = None
        for part in parts:
            if part["type"] == "assistant":
                model = part["message"]["model"]
            elif part.get("subtype") == "init":
                version = part.get("claude_code_version")
        if result["result"] and not model:
            raise JudgeError("The claude command didn't say which model answered")
        return result["result"], model, {"claude_version": version}


def is_refused(data):
    """Every provider has its own way to say that a safety check stopped the question or the answer."""
    match data:
        # Google adds a reason, like "content_filter: OTHER", and leaves out the message.
        case {"choices": [{"finish_reason": str(finish)}]} if finish.startswith("content_filter"):
            return True
        # When a model of OpenAI refuses, the content is null.
        case {"choices": [{"message": dict(message)}]}:
            return message.get("content") is None
        case {"error": {"code": "invalid_prompt" | "content_filter"}}:
            return True
    return False


class ApiJudge:
    """Asks any provider with an address in the style of OpenAI, with the user's own key."""

    def __init__(self, address, model):
        self.model = model
        self.settings = {"address": address}
        self.key = read_key("GRADER_API_KEY")
        if not self.key:
            sys.exit("Add your API key to proceed. It goes in the environment variable GRADER_API_KEY.")

    def send(self, message):
        """Returns the status and the text of the reply."""
        url = urlsplit(self.settings["address"])
        messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": message}]
        body = json.dumps({"model": self.model, "messages": messages})
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            # Some providers turn away programs that don't give a name.
            "User-Agent": "grader",
        }
        # urllib would also send the key to a proxy, and to another address after a redirect.
        connect = HTTPSConnection if url.scheme == "https" else HTTPConnection
        with closing(connect(url.netloc, timeout=TIME_LIMIT)) as connection:
            connection.request("POST", f"{url.path}/chat/completions", body, headers)
            response = connection.getresponse()
            text = response.read().decode(errors="replace")
        if 300 <= response.status < 400:
            text = f"the address redirects to {response.getheader('Location')}"
        return response.status, text or response.reason

    def ask(self, message):
        """Returns the reply, the model that wrote it, and what else to save. The reply is None after a refusal."""
        try:
            status, text = self.send(message)
        except (OSError, HTTPException) as error:
            raise CallFailed(f"The call failed: {without_key(str(error), self.key)}")
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if is_refused(data):
            return None, self.model, {}

        reason = text
        match data:
            case {"model": str(model), "choices": [{"message": {"content": str(reply)}}]}:
                return reply, model, {}
            # Google puts its errors in a list.
            case {"error": {"message": words}} | [{"error": {"message": words}}]:
                reason = words
        problem = "The call failed: " + without_key(f"{status}, {reason}", self.key)
        busy = status in (408, 429) or status >= 500
        if busy and not any(sign in text for sign in NO_CREDIT):
            raise CallFailed(problem)
        raise JudgeError(problem)


class FakeJudge:
    """Gives the replies from a file, and finds them by the problem and the comment in the message."""

    def __init__(self, path):
        content = read_json(path)
        self.model = content["model"]
        self.settings = {}
        self.questions = content["questions"]
        self.lock = Lock()

    def ask(self, message):
        with self.lock:
            for question in self.questions:
                if question["problem"] in message and question["comment"] in message and question["replies"]:
                    reply = question["replies"].pop(0)
                    if reply is None:
                        return None, self.model, {}
                    return json.dumps(reply), self.model, {}
        raise CallFailed("The call failed: the fake judge has no reply left for this question")
