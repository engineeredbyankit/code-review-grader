import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from grader.__main__ import main

PROJECT = Path(__file__).parent.parent
KEY = "keys/C01.json"
RUN1 = "reviews/C01-R1-run1.json"
RUN2 = "reviews/C01-R1-run2.json"
NO_PROBLEMS = "Answer keys: 1, reviews: 3, no problems found"
GONE = object()
FILE_COMMENT = {
    "id": "c1", "kind": "file", "file": "shop/tax.py",
    "version": None, "start_line": None, "end_line": None,
    "text": "Where are the tests for this file?",
}


@pytest.fixture
def check(tmp_path, monkeypatch, capsys):
    """Runs check on a copy of the example and returns the exit code and the printed lines."""
    shutil.copytree(PROJECT / "example", tmp_path, dirs_exist_ok=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["grader", "check", "--keys", "keys", "--reviews", "reviews"])
    return lambda: (main(), capsys.readouterr().out.splitlines())


def edit(file, path, value):
    """Changes one value, such as "issues.0.severity". GONE takes the field out."""
    content = json.loads(Path(file).read_text())
    *parents, field = [int(part) if part.isdigit() else part for part in path.split(".")]
    item = content
    for part in parents:
        item = item[part]
    if value is GONE:
        del item[field]
    else:
        item[field] = value
    Path(file).write_text(json.dumps(content))


@pytest.mark.parametrize("file, path, value, problem", [
    (RUN1, "comments.0.id", GONE, "comment 1, id: is missing"),
    (KEY, "issues.0.places", [], "issue 1, places: is empty"),
    (RUN1, "comments.0.text", "", "comment 1, text: is empty"),
    (KEY, "change_id", 1, "change_id: must be text"),
    (KEY, "change_id", "shop/12", "change_id: must not have a slash in it"),
    (RUN1, "change_id", "../C01", "change_id: must not have a slash in it"),
    (RUN1, "reviewer", "R/1", "reviewer: must not have a slash in it"),
    (KEY, "issues", {}, "issues: must be a list of objects"),
    (KEY, "issues", ["C01-1"], "issues: must be a list of objects"),
    (KEY, "issues.0.counts", "2% is wrong", "issue 1, counts: must be a list of strings, none of them empty"),
    (KEY, "issues.0.counts", [2], "issue 1, counts: must be a list of strings, none of them empty"),
    (KEY, "issues.0.counts", ["2% is wrong", ""], "issue 1, counts: must be a list of strings, none of them empty"),
    (RUN1, "finished", "yes", "finished: must be true or false"),
    (RUN1, "run", True, "run: must be a whole number, 1 or higher"),
    (KEY, "spec_version", 1.0, 'spec_version: must be "1.0"'),
    (RUN1, "spec_version", "2.0", 'spec_version: must be "1.0"'),
    (KEY, "base_commit", 1, "base_commit: must be a full commit ID, 40 characters from 0-9 and a-f"),
    (KEY, "head_commit", "2222222", "head_commit: must be a full commit ID, 40 characters from 0-9 and a-f"),
    (KEY, "issues.0.severity", "urgent", 'issue 1, severity: must be "high" or "medium" or "low"'),
    (KEY, "issues.0.places.0.version", "new", 'issue 1, place 1, version: must be "after" or "before"'),
    (RUN1, "comments.0.kind", "summary", 'comment 1, kind: must be "line" or "file" or "general"'),
    (RUN2, "run", 1, f'run: the name "C01-R1-run1" is already taken by {RUN1}'),
    (RUN1, "change_id", "C02", 'change_id: there is no answer key for "C02"'),
    (KEY, "issues.0.places.0.start_line", 0, "issue 1, place 1, start_line: must be a whole number, 1 or higher"),
    (RUN1, "comments.0.file", None, "comment 1, file: must be text"),
    (RUN1, "comments.0.end_line", None, "comment 1, end_line: must be a whole number, 1 or higher"),
    (RUN1, "comments.0", FILE_COMMENT | {"file": None}, "comment 1, file: must be text"),
    (RUN1, "comments.0", FILE_COMMENT | {"end_line": 5}, "comment 1, end_line: must be null for this kind of comment"),
    (RUN1, "comments.2.file", "", "comment 3, file: must be null for this kind of comment"),
])
def test_problem(check, file, path, value, problem):
    edit(file, path, value)
    assert check() == (1, [f"{file}, {problem}"])


@pytest.mark.parametrize("file, path, value", [
    (KEY, "issues", []),
    (KEY, "issues.0.notes", ""),
    (KEY, "issues.0.places.0.name", ""),
    (KEY, "issues.0.places.0.name", GONE),
    (RUN1, "comments", []),
    (RUN1, "comments.0", FILE_COMMENT),
])
def test_allowed(check, file, path, value):
    edit(file, path, value)
    assert check() == (0, [NO_PROBLEMS])


def test_example(check):
    assert check() == (0, [NO_PROBLEMS])


def test_four_problems_at_once(check):
    edit(KEY, "issues.0.severity", GONE)
    edit(KEY, "issues.0.points", 5)
    edit(KEY, "issues.0.places.1.end_line", 19)
    edit(RUN1, "comments.1.id", "c1")
    assert check() == (1, [
        f"{KEY}, issue 1, severity: is missing",
        f"{KEY}, issue 1, points: is not a known field",
        f"{KEY}, issue 1, place 2, end_line: comes before start_line",
        f'{RUN1}, id: "c1" is used more than once',
    ])


def test_repeated_issue_id(check):
    edit(KEY, "issues", json.loads(Path(KEY).read_text())["issues"] * 2)
    assert check() == (1, [f'{KEY}, id: "C01-1" is used more than once'])


@pytest.mark.parametrize("path, value, problem", [
    ("issues.0.id", "C02-1", f'change_id: "C01" is also used in {KEY}'),
    ("change_id", "C02", f'id: "C01-1" is also used in {KEY}'),
])
def test_copied_key(check, path, value, problem):
    shutil.copy(KEY, "keys/C02.json")
    edit("keys/C02.json", path, value)
    assert check() == (1, [f"keys/C02.json, {problem}"])


def test_second_change(check):
    shutil.copy(KEY, "keys/C02.json")
    edit("keys/C02.json", "change_id", "C02")
    edit("keys/C02.json", "issues.0.id", "C02-1")
    shutil.copy(RUN1, "reviews/C02-R1-run1.json")
    edit("reviews/C02-R1-run1.json", "change_id", "C02")
    assert check() == (0, ["Answer keys: 2, reviews: 4, no problems found"])


def test_second_reviewer(check):
    shutil.copy(RUN1, "reviews/C01-R2-run1.json")
    edit("reviews/C01-R2-run1.json", "reviewer", "R2")
    assert check() == (0, ["Answer keys: 1, reviews: 4, no problems found"])


@pytest.mark.parametrize("first, second, name", [
    (("C01", "B-C"), ("C01-B", "C"), "C01-B-C-run1"),
    (("C01", "R1"), ("C01", "r1"), "C01-r1-run1"),
])
def test_same_name(check, first, second, name):
    shutil.copy(KEY, "keys/C01-B.json")
    edit("keys/C01-B.json", "change_id", "C01-B")
    edit("keys/C01-B.json", "issues.0.id", "C01-B-1")
    edit(RUN2, "run", 1)
    for file, (change, reviewer) in (RUN1, first), (RUN2, second):
        edit(file, "change_id", change)
        edit(file, "reviewer", reviewer)
    assert check() == (1, [f'{RUN2}, run: the name "{name}" is already taken by {RUN1}'])


def test_unfinished_run(check):
    edit(RUN2, "finished", False)
    assert check() == (0, [f"{RUN2}: not finished, so it won't be graded", NO_PROBLEMS])


@pytest.mark.parametrize("content, problem", [
    ("", "can't be read, Expecting value: line 1 column 1 (char 0)"),
    ('{"issues": [{"severity": "high", "severity": "low"}]}',
     'can\'t be read, "severity" appears more than once in the same object'),
    ("[]", "must be an object"),
])
def test_unreadable_file(check, content, problem):
    Path(KEY).write_text(content)
    assert check() == (1, [f"{KEY}: {problem}"])


def test_folder_without_answer_keys(check):
    Path(KEY).unlink()
    assert check() == (1, ["keys: there are no answer keys in this folder"])


@pytest.mark.parametrize("arguments, problem", [
    ([], "required: command"),
    (["check", "--keys", "keys"], "required: --reviews"),
    (["check", "--reviews", "reviews"], "required: --keys"),
    (["check", "--keys", "key", "--reviews", "reviews"], "key is not a folder"),
    (["grade", "--keys", "keys", "--reviews", "reviews"], "required: --answers"),
    (["grade", "--parallel", "0"], "--parallel: must be a whole number, 1 or higher"),
    (["grade", "--parallel", "two"], "--parallel: must be a whole number, 1 or higher"),
    (["grade", "--address", "http://api.example.com/v1"], "--address: must start with https://"),
    (["grade", "--address", "api.example.com/v1"], "--address: must start with https://"),
    (["grade", "--address", "https://me:made-up@api.example.com"], '--address: must not have an "@" or a "?" in it'),
    (["grade", "--address", "https://api.example.com?key=made-up"], '--address: must not have an "@" or a "?" in it'),
    (["grade", "--keys", "keys", "--reviews", "keys", "--answers", "keys", "--address", "https://localhost"],
     "--address needs --model too"),
])
def test_wrong_arguments(check, monkeypatch, capsys, arguments, problem):
    monkeypatch.setattr("sys.argv", ["grader", *arguments])
    with pytest.raises(SystemExit):
        check()
    assert problem in capsys.readouterr().err


def test_command_line():
    command = [sys.executable, "-m", "grader", "check", "--keys", "example", "--reviews", "example/reviews"]
    run = subprocess.run(command, cwd=PROJECT, capture_output=True, text=True)
    assert (run.returncode, run.stdout) == (1, "example: there are no answer keys in this folder\n")
