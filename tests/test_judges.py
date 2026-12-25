import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from grader.__main__ import main
from grader.judges import CallFailed, ClaudeJudge, JudgeError
from grader.question import INSTRUCTIONS

EXAMPLE = Path(__file__).parent.parent / "example"
REVIEW = Path("reviews/C01-R1-run3.json")
SAVED = Path("answers/C01-R1-run3-answers.json")
MODEL = "claude-sonnet-5-6"
ANSWER = {"reason": "It only warns.", "quote": "", "answer": "no", "why_not": "vague", "says_why": None}
UNSURE = ANSWER | {"reason": "3 bad answers in a row", "answer": "unsure", "why_not": None}
VERSION = {"claude_version": "2.1.358"}
INIT = {"type": "system", "subtype": "init", "claude_code_version": "2.1.358"}
UNWANTED = [
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_EFFORT_LEVEL", "GRADER_API_KEY", "GRADER_GITHUB_TOKEN",
]

# Takes the place of the real command, so that no test ever calls a model.
COMMAND = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

names = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_EFFORT_LEVEL", "GRADER_API_KEY",
         "GRADER_GITHUB_TOKEN", "CLAUDE_CODE_MAX_RETRIES", "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK"]
message = sys.stdin.read()
# The real command does this too, with every file that the message names with an @.
if os.environ.get("CLAUDE_CODE_DISABLE_ATTACHMENTS") != "1":
    message += "".join(Path(word[1:]).read_text() for word in message.split() if word[0] == "@")
call = {
    "options": sys.argv[1:],
    "message": message,
    "environment": {name: os.environ[name] for name in names if name in os.environ},
    "folder": os.getcwd(),
    "files": os.listdir(),
}
Path.home().joinpath(f"call-{os.getpid()}.json").write_text(json.dumps(call))
print(Path.home().joinpath("output.json").read_text())
"""


@pytest.fixture(scope="session")
def command(tmp_path_factory):
    # Made only once, because macOS checks every new program before its first start.
    path = tmp_path_factory.mktemp("bin") / "claude"
    path.write_text(COMMAND)
    path.chmod(0o700)
    return path


@pytest.fixture(autouse=True)
def home(command, tmp_path, monkeypatch):
    """Gives every test its own home folder, where even the real command wouldn't be signed in."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(command.parent), prepend=os.pathsep)
    for name in UNWANTED:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def grade(monkeypatch, capsys):
    """Grades one run with one comment, and returns the exit code and the printed lines."""
    shutil.copytree(EXAMPLE / "keys", "keys")
    REVIEW.parent.mkdir()
    shutil.copy(EXAMPLE / REVIEW, REVIEW)
    SAVED.parent.mkdir()
    folders = ["--keys", "keys", "--reviews", "reviews", "--answers", "answers"]
    monkeypatch.setattr("sys.argv", ["grader", "grade", *folders, "--parallel", "1", "--yes"])
    return lambda: (main(), capsys.readouterr().out.splitlines())


def set_output(models=(MODEL,), first=INIT, **result):
    """Sets what the command prints: who wrote the answer, and what's different from a normal result."""
    Path("output.json").write_text(json.dumps([
        first,
        *[{"type": "assistant", "message": {"model": model}} for model in models],
        {"type": "result", "is_error": False, "safety_stops": 0, "result": json.dumps(ANSWER)} | result,
    ]))


def set_comment(text):
    review = json.loads(REVIEW.read_text())
    review["comments"][0]["text"] = text
    REVIEW.write_text(json.dumps(review))


def calls():
    return [json.loads(path.read_text()) for path in Path().glob("call-*.json")]


def ask():
    return ClaudeJudge(MODEL).ask("A question")


def test_call(monkeypatch):
    for name in UNWANTED:
        monkeypatch.setenv(name, "made-up")
    set_output()
    assert ask() == (json.dumps(ANSWER), MODEL, VERSION)
    [call] = calls()
    assert call["options"] == [
        "-p", "--model", MODEL, "--effort", "medium", "--system-prompt", INSTRUCTIONS,
        "--output-format", "json", "--verbose",
        "--safe-mode", "--setting-sources", "", "--tools", "", "--disallowedTools", "mcp__*",
        "--strict-mcp-config", "--no-session-persistence",
    ]
    assert call["message"] == "A question"
    assert call["environment"] == {"CLAUDE_CODE_MAX_RETRIES": "0", "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1"}
    assert call["files"] == []
    assert not Path(call["folder"]).exists()


def test_shell_command_in_a_comment(grade, tmp_path):
    file = tmp_path / "made-up-file"
    text = f"$(touch {file}) `touch {file}` '; touch {file}; \"é"
    set_comment(text)
    set_output()
    assert grade()[0] == 0
    assert all(text in call["message"] for call in calls())
    assert not file.exists()


def test_file_path_in_a_comment(grade, tmp_path):
    file = tmp_path / "private.txt"
    file.write_text("private text")
    set_comment(f"See @{file}")
    set_output()
    assert grade()[0] == 0
    assert not any("private text" in call["message"] for call in calls())


@pytest.mark.parametrize("models, reply, answer", [
    ([MODEL], json.dumps(ANSWER), ANSWER),
    ([MODEL], "Sorry", UNSURE),
    ([], "", UNSURE),
])
def test_saved_answers(grade, models, reply, answer):
    set_output(models, result=reply)
    assert grade() == (0, [f"Calls: 3, judge: {MODEL}", "Questions left: 0, refused answers: 0"])
    saved = json.loads(SAVED.read_text())
    assert (saved["judge"]["model"], saved["judge"]["settings"]) == (MODEL, {"effort": "medium"})
    assert saved["questions"][0]["answers"] == [answer | VERSION] * 3


def test_usage_limit_stops_right_away(grade):
    limit = "You've hit your 5-hour limit · resets 6:04pm"
    set_output(is_error=True, api_error="usage_limit_reached", result=limit)
    assert grade() == (1, [f"Calls: 3, judge: {MODEL}", limit, "Questions left: 1, refused answers: 0"])
    assert len(calls()) == 1


def test_short_model_name(grade):
    set_output()
    sys.argv += ["--model", "sonnet"]
    problem = "claude-sonnet-5-6 answered instead of sonnet"
    assert grade() == (1, ["Calls: 3, judge: sonnet", problem, "Questions left: 1, refused answers: 0"])


@pytest.mark.parametrize("models, reply, writer", [
    (["claude-sonnet-5"], "{}", "claude-sonnet-5"),
    ([MODEL, "claude-sonnet-5"], "{}", "claude-sonnet-5"),
    ([], "", None),
])
def test_model_that_wrote_the_answer(models, reply, writer):
    set_output(models, result=reply, modelUsage={MODEL: {}})
    assert ask() == (reply, writer, VERSION)


def test_reply_from_an_unknown_model():
    set_output(models=[])
    with pytest.raises(JudgeError, match="^The claude command didn't say which model answered$"):
        ask()


@pytest.mark.parametrize("first", [{"type": "system"}, {"type": "system", "subtype": "init"}])
def test_output_without_a_version(first):
    set_output(first=first)
    assert ask() == (json.dumps(ANSWER), MODEL, {"claude_version": None})


@pytest.mark.parametrize("result", [
    {"safety_stops": 2, "is_error": True, "result": "Refused"},
    # Refused once, and then answered another question
    {"safety_stops": 1},
])
def test_refused(result):
    set_output(**result)
    assert ask() == (None, MODEL, {})


def test_error_that_looks_like_an_answer():
    set_output(is_error=True)
    with pytest.raises(CallFailed, match='^The call failed: {"reason": "It only warns."'):
        ask()


def test_command_crashes():
    # Without an output.json, the made-up command only prints an error.
    with pytest.raises(CallFailed, match="(?s)^The call failed: Traceback .* No such file"):
        ask()


def test_no_result():
    Path("output.json").write_text('[{"type": "system"}]')
    with pytest.raises(CallFailed, match="^The call failed: no answer$"):
        ask()


def test_time_limit(monkeypatch):
    monkeypatch.setattr("grader.judges.TIME_LIMIT", 0.001)
    with pytest.raises(CallFailed, match="^The call failed: no answer after 0.001 seconds$"):
        ask()


def test_not_installed(grade, monkeypatch):
    monkeypatch.setenv("PATH", "nowhere")
    problem = "The claude command isn't installed"
    assert grade() == (1, [f"Calls: 3, judge: {MODEL}", problem, "Questions left: 1, refused answers: 0"])
