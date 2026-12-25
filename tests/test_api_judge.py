import json
import shutil
import socket
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from grader.__main__ import main
from grader.grade import WAITS
from grader.judges import ApiJudge
from grader.question import INSTRUCTIONS

EXAMPLE = Path(__file__).parent.parent / "example"
REVIEW = Path("reviews/C01-R1-run3.json")
SAVED = Path("answers/C01-R1-run3-answers.json")
KEY = "made-up-Q7vX2mLr9TzW4kBn"
MODEL = "model-5.5"
ANSWER = {"reason": "It’s only a warning.", "quote": "", "answer": "no", "why_not": "vague", "says_why": None}
UNSURE = ANSWER | {"reason": "3 bad answers in a row", "answer": "unsure", "why_not": None}
REFUSED = UNSURE | {"reason": "A safety check stopped this question, so it wasn't asked again"}
QUOTA = "You exceeded your current quota, please check your plan and billing details."
CALLS = f"Calls: 3, judge: {MODEL}"
LEFT = "Questions left: 1, refused answers: 0"
NO_KEY = "Add your API key to proceed. It goes in the environment variable GRADER_API_KEY."
ODD_KEY = "GRADER_API_KEY has a space, a line break or another character that can't be in a key"


def reply_with(content, model=MODEL):
    return {"model": model, "choices": [{"index": 0, "finish_reason": "stop", "message": {"content": content}}]}


def error(message, **fields):
    return {"error": {"message": message} | fields}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls.append((self.path, self.headers, body))
        # Without a reply, the server only closes the connection.
        if self.server.reply:
            status, content, headers = self.server.reply
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(content)

    # After some redirects, a call would come in as a GET.
    do_GET = do_POST

    def log_message(self, *args):
        pass


class Provider(ThreadingHTTPServer):
    """A small server on this computer that answers like a provider, and remembers every call."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server_port}/v1"
        self.calls = []
        self.set_reply(200, reply_with(json.dumps(ANSWER)))

    def set_reply(self, status, content, **headers):
        if not isinstance(content, bytes):
            content = json.dumps(content, ensure_ascii=False).encode()
        self.reply = status, content, headers


@contextmanager
def started():
    with Provider() as server:
        Thread(target=server.serve_forever, args=[0.01]).start()
        yield server
        server.shutdown()


@pytest.fixture
def provider():
    with started() as server:
        yield server


@pytest.fixture
def other():
    with started() as server:
        yield server


@pytest.fixture
def grade(provider, tmp_path, monkeypatch, capsys):
    """Grades one run with one comment, and returns the exit code and the printed lines."""
    monkeypatch.chdir(tmp_path)
    shutil.copytree(EXAMPLE / "keys", "keys")
    REVIEW.parent.mkdir()
    shutil.copy(EXAMPLE / REVIEW, REVIEW)
    SAVED.parent.mkdir()
    folders = ["--keys", "keys", "--reviews", "reviews", "--answers", "answers"]
    judge = ["--address", f"{provider.address}/", "--model", MODEL]
    monkeypatch.setattr("sys.argv", ["grader", "grade", *folders, *judge, "--parallel", "1", "--yes"])
    monkeypatch.setattr("grader.grade.WAITS", [0] * len(WAITS))
    monkeypatch.setenv("GRADER_API_KEY", KEY)
    # Even a mistake in the code can't start the real claude command here.
    monkeypatch.setenv("PATH", "")

    def run():
        code = main()
        printed = capsys.readouterr()
        saved = "".join(path.read_text() for path in SAVED.parent.iterdir())
        # No test may print or save any part of the key.
        for i in range(len(KEY) - 4):
            assert KEY[i:i + 5] not in printed.out + printed.err + saved
        return code, printed.out.splitlines()

    return run


def saved_answers():
    return json.loads(SAVED.read_text())["questions"][0]["answers"]


def test_call(provider, monkeypatch):
    monkeypatch.setenv("GRADER_API_KEY", KEY)
    assert ApiJudge(provider.address, MODEL).ask("Is it “2%”?") == (json.dumps(ANSWER), MODEL, {})
    [(path, headers, body)] = provider.calls
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert headers["Content-Type"] == "application/json"
    assert headers["User-Agent"] == "grader"
    assert json.loads(body) == {
        "model": MODEL,
        "messages": [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": "Is it “2%”?"}],
    }


def test_saved_answers(grade, provider):
    provider.set_reply(200, reply_with(json.dumps(ANSWER), model=f"{MODEL}-2026-04-23"))
    assert grade() == (0, [CALLS, "Questions left: 0, refused answers: 0"])
    saved = json.loads(SAVED.read_text())
    assert (saved["judge"]["model"], saved["answered_by"]) == (MODEL, f"{MODEL}-2026-04-23")
    assert saved["judge"]["settings"] == {"address": provider.address}
    assert saved_answers() == [ANSWER] * 3


def test_another_address(grade, other):
    grade()
    sys.argv += ["--address", other.address]
    assert grade() == (1, [f"{SAVED}: the judge has changed since the first answers were saved"])
    assert other.calls == []


@pytest.mark.parametrize("status, code, message, calls", [
    (400, None, "Your credit balance is too low to access the Anthropic API.", 1),
    (400, "cyber_policy", "Your access is limited for now.", 1),
    (401, "invalid_api_key", "Invalid API key", 1),
    (402, "billing_error", "There's no credit left.", 1),
    (404, "model_not_found", f"The model `{MODEL}` does not exist or you do not have access to it.", 1),
    (429, "insufficient_quota", QUOTA, 1),
    (429, "credit_balance_exhausted", "There's no credit left.", 1),
    (429, "project_spend_limit_exceeded", "This project has reached its limit.", 1),
    (429, "organization_usage_limit_exceeded", "Your organization has reached its limit.", 1),
    (429, None, "You have reached your API usage limits: you will regain access on 2027-01-01.", 1),
    (408, None, "The request took too long.", 3),
    (429, "rate_limit_exceeded", "Rate limit reached. Please try again in 6s.", 3),
    (500, None, "The server had an error.", 3),
    (529, "overloaded_error", "Overloaded", 3),
])
def test_failed_call(grade, provider, status, code, message, calls):
    provider.set_reply(status, error(message, code=code))
    assert grade() == (1, [CALLS, f"The call failed: {status}, {message}", LEFT])
    assert len(provider.calls) == calls


def test_busy_with_the_text_for_no_credit(grade, provider):
    # Google uses the same sentence for a limit per minute, and puts its errors in a list.
    provider.set_reply(429, [error(QUOTA, code=429, status="RESOURCE_EXHAUSTED")])
    assert grade() == (1, [CALLS, f"The call failed: 429, {QUOTA}", LEFT])
    assert len(provider.calls) == 3


@pytest.mark.parametrize("content, line", [
    # OpenAI shows the start and the end of a wrong key, and Google shows all of a suspended one.
    (error(f"Incorrect API key provided: {KEY[:8]}******{KEY[-4:]}. Look it up in your account."),
     "Incorrect API key provided: *** Look it up in your account."),
    ([error(f"Permission denied: Consumer 'api_key:{KEY}' has been suspended.")],
     "Permission denied: Consumer *** has been suspended."),
    (error(f"The key starts with {KEY[:5]} and ends with {KEY[-5:]}"), "The key starts with *** and ends with ***"),
    # Four characters in a row can also be part of a normal word.
    (error("This call was made too late."), "This call was made too late."),
    (f"<p>\n  Authorization: Bearer {KEY}\n</p>".encode(), "<p> Authorization: Bearer *** </p>"),
    (b"long " * 200, "long " * 99),
    (b"Caf\xe9", "Caf\ufffd"),
    (b"", "Bad Request"),
])
def test_error_text(grade, provider, content, line):
    provider.set_reply(400, content)
    assert grade() == (1, [CALLS, f"The call failed: 400, {line}", LEFT])


@pytest.mark.parametrize("content", [
    # Some models send a list of parts instead of a text.
    reply_with([]),
    reply_with("{}", model=None),
    {"model": MODEL, "choices": [{"finish_reason": None, "message": None}]},
])
def test_reply_that_cannot_be_used(grade, provider, content):
    provider.set_reply(200, content)
    assert grade() == (1, [CALLS, f"The call failed: 200, {json.dumps(content)}", LEFT])
    assert len(provider.calls) == 1


@pytest.mark.parametrize("status, content", [
    # Google
    (200, {"choices": [{"finish_reason": "content_filter: OTHER", "index": 0}]}),
    (200, {"model": MODEL, "choices": [{"finish_reason": "stop", "message": {"role": "assistant"}}]}),
    # OpenAI
    (200, {"model": MODEL, "choices": [{"finish_reason": "content_filter", "message": {"content": '{"reason": "It'}}]}),
    (200, reply_with(None)),
    (400, error("Your prompt was flagged.", code="invalid_prompt")),
    # Azure
    (400, error("The prompt was filtered.", code="content_filter")),
])
def test_refused(grade, provider, status, content):
    provider.set_reply(status, content)
    assert grade() == (0, [CALLS, "Questions left: 0, refused answers: 1"])
    assert saved_answers() == [REFUSED] * 3
    assert len(provider.calls) == 1


def test_empty_reply(grade, provider):
    provider.set_reply(200, reply_with(""))
    assert grade() == (0, [CALLS, "Questions left: 0, refused answers: 0"])
    assert saved_answers() == [UNSURE] * 3


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect(grade, provider, other, status):
    target = f"{other.address}/chat/completions"
    provider.set_reply(status, b"", Location=target)
    assert grade() == (1, [CALLS, f"The call failed: {status}, the address redirects to {target}", LEFT])
    assert (len(provider.calls), other.calls) == (1, [])


def test_https_is_encrypted(grade, provider):
    # This server only understands http, so a call can only arrive when it isn't encrypted.
    sys.argv += ["--address", provider.address.replace("http", "https")]
    assert grade()[0] == 1
    assert provider.calls == []


def test_proxy(grade, provider, other, monkeypatch):
    monkeypatch.setenv("http_proxy", other.address)
    assert grade()[0] == 0
    assert (len(provider.calls), other.calls) == (3, [])


def test_broken_connection(grade, provider):
    provider.set_reply(200, b"{}", **{"Content-Length": "9"})
    assert grade() == (1, [CALLS, "The call failed: IncompleteRead(2 bytes read, 7 more expected)", LEFT])
    provider.reply = None
    assert grade() == (1, [CALLS, "The call failed: Remote end closed connection without response", LEFT])
    assert len(provider.calls) == 6


def test_no_answer(grade, monkeypatch):
    monkeypatch.setattr("grader.judges.TIME_LIMIT", 0.01)
    with socket.create_server(("127.0.0.1", 0)) as server:
        sys.argv += ["--address", f"http://localhost:{server.getsockname()[1]}"]
        assert grade() == (1, [CALLS, "The call failed: timed out", LEFT])
    assert "Connection refused" in grade()[1][1]


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_line_break_at_the_end_of_the_key(grade, provider, monkeypatch, end):
    monkeypatch.setenv("GRADER_API_KEY", KEY + end)
    assert grade()[0] == 0
    assert provider.calls[0][1]["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("key, problem", [
    ("", NO_KEY),
    ("\r\n", NO_KEY),
    (f"{KEY}\n{KEY}", ODD_KEY),
    (f"{KEY} {KEY}", ODD_KEY),
    (f"“{KEY}”", ODD_KEY),
])
def test_key_that_cannot_work(grade, provider, monkeypatch, key, problem):
    monkeypatch.setenv("GRADER_API_KEY", key)
    with pytest.raises(SystemExit) as stop:
        grade()
    assert str(stop.value) == problem
    assert provider.calls == []


def test_no_key(grade, monkeypatch):
    monkeypatch.delenv("GRADER_API_KEY")
    with pytest.raises(SystemExit, match=NO_KEY):
        grade()


def test_short_key(grade, provider, monkeypatch):
    monkeypatch.setenv("GRADER_API_KEY", "abc")
    provider.set_reply(401, b"Wrong key: abc")
    assert grade() == (1, [CALLS, "The call failed: 401, Wrong key: ***", LEFT])
