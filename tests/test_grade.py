import json
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import date
from hashlib import sha256
from itertools import chain, count, repeat
from pathlib import Path

import pytest

from grader.__main__ import main
from grader.grade import WAITS
from grader.judges import CallFailed, FakeJudge, JudgeError
from grader.question import VERSION, text_fingerprint

PROJECT = Path(__file__).parent.parent
EXAMPLE = PROJECT / "example"
KEY = Path("keys/C01.json")
REVIEW1 = Path("reviews/C01-R1-run1.json")
REVIEW2 = Path("reviews/C01-R1-run2.json")
REVIEW3 = Path("reviews/C01-R1-run3.json")
FAKE = Path("fake/answers.json")
RUN1 = Path("answers/C01-R1-run1-answers.json")
RUN2 = Path("answers/C01-R1-run2-answers.json")
RUN3 = Path("answers/C01-R1-run3-answers.json")
NO_REPLY = "The call failed: the fake judge has no reply left for this question"
UNSURE = {
    "reason": "3 bad answers in a row", "quote": "", "answer": "unsure", "why_not": None, "says_why": None,
}
REFUSED = UNSURE | {"reason": "A safety check stopped this question, so it wasn't asked again"}


@pytest.fixture
def grade(tmp_path, monkeypatch, capsys):
    """Runs grade on a copy of the example, one call at a time, and returns the exit code and the printed lines."""
    shutil.copytree(EXAMPLE, tmp_path, dirs_exist_ok=True)
    (tmp_path / "answers").mkdir()
    monkeypatch.chdir(tmp_path)
    folders = ["--keys", "keys", "--reviews", "reviews", "--answers", "answers"]
    monkeypatch.setattr("sys.argv", ["grader", "grade", *folders, "--fake", str(FAKE), "--parallel", "1"])
    monkeypatch.setattr("builtins.input", lambda question: "y")
    monkeypatch.setattr("grader.grade.WAITS", [0] * len(WAITS))
    # Even a mistake in the code can't start the real claude command here.
    monkeypatch.setenv("PATH", "")
    return lambda: (main(), capsys.readouterr().out.splitlines())


def load(path):
    return json.loads(path.read_text())


def write(path, content):
    path.write_text(json.dumps(content))


def edit(path, **fields):
    write(path, load(path) | fields)


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def set_replies(number, replies):
    questions = load(FAKE)["questions"]
    questions[number]["replies"] = replies
    edit(FAKE, questions=questions)


def replies_to(number):
    return load(EXAMPLE / FAKE)["questions"][number]["replies"]


def set_names(monkeypatch, names):
    """The judge gives its normal replies, but under these names."""
    names, ask = iter(names), FakeJudge.ask
    monkeypatch.setattr(FakeJudge, "ask", lambda self, message: (ask(self, message)[0], next(names), {}))


def left(questions, refused=0):
    return f"Questions left: {questions}, refused answers: {refused}"


def count_answers(path):
    return [len(question["answers"]) for question in load(path)["questions"]]


def test_example(grade):
    assert grade() == (0, ["Calls: 15, judge: fake-1", left(0)])
    assert load(RUN1) == {
        "change_id": "C01",
        "reviewer": "R1",
        "run": 1,
        "answer_key_fingerprint": fingerprint(KEY),
        "review_fingerprint": fingerprint(REVIEW1),
        "judge": {
            "model": "fake-1",
            "settings": {},
            "instructions_version": VERSION,
            "instructions_fingerprint": text_fingerprint(),
        },
        "answered_by": "fake-1",
        "date": date.today().isoformat(),
        "refused": 0,
        "questions": [
            {"issue": "C01-1", "comment": "c1", "on_listed_place": True, "answers": replies_to(0)},
            {"issue": "C01-1", "comment": "c2", "on_listed_place": True, "answers": replies_to(1)},
            {"issue": "C01-1", "comment": "c3", "on_listed_place": False, "answers": replies_to(2)},
        ],
    }
    assert load(RUN2)["questions"][0]["answers"] == replies_to(3)
    assert load(RUN3)["questions"][0]["answers"] == replies_to(4)


def test_second_change_with_two_issues(grade):
    yes = {"reason": "It's the rate.", "quote": "is 2%", "answer": "yes", "why_not": None, "says_why": True}
    no = {"reason": "It's not the sort.", "quote": "", "answer": "no", "why_not": "different", "says_why": None}
    comment = load(REVIEW3)["comments"][0]["text"]
    issue = load(KEY)["issues"][0]
    write(Path("reviews/C02.json"), load(REVIEW3) | {"change_id": "C02"})
    write(Path("keys/C02.json"), load(KEY) | {"change_id": "C02", "issues": [
        issue | {"id": "C02-1", "problem": "The sort is missing"},
        issue | {"id": "C02-2", "problem": "The rate is wrong"},
    ]})
    edit(FAKE, questions=load(FAKE)["questions"] + [
        {"problem": "The rate is wrong", "comment": comment, "replies": [yes] * 3},
        {"problem": "The sort is missing", "comment": comment, "replies": [no] * 3},
    ])
    assert grade()[0] == 0
    questions = load(Path("answers/C02-R1-run3-answers.json"))["questions"]
    assert {question["issue"]: question["answers"] for question in questions} == {
        "C02-1": [no] * 3,
        "C02-2": [yes] * 3,
    }


def test_every_run_saves_the_fingerprints_of_its_own_files(grade):
    other_key, other_review = Path("keys/C02.json"), Path("reviews/C02-R1-run3.json")
    issue = load(KEY)["issues"][0] | {"id": "C02-1"}
    write(other_key, load(KEY) | {"change_id": "C02", "issues": [issue]})
    write(other_review, load(REVIEW3) | {"change_id": "C02"})
    set_replies(4, replies_to(4) * 2)
    grade()
    for answers, key, review in [
        (RUN1, KEY, REVIEW1),
        (RUN2, KEY, REVIEW2),
        (RUN3, KEY, REVIEW3),
        (Path("answers/C02-R1-run3-answers.json"), other_key, other_review),
    ]:
        saved = load(answers)
        assert saved["answer_key_fingerprint"] == fingerprint(key)
        assert saved["review_fingerprint"] == fingerprint(review)


@pytest.mark.parametrize("path, fields, calls", [
    (REVIEW2, {"finished": False}, 12),
    (REVIEW2, {"comments": []}, 12),
    (KEY, {"issues": []}, 0),
])
def test_nothing_to_ask(grade, path, fields, calls):
    edit(path, **fields)
    assert grade() == (0, [f"Calls: {calls}, judge: fake-1", left(0)])
    assert not RUN2.exists()


@pytest.mark.parametrize("reply, code", [("y", 0), ("Yes", 0), ("n", 1), ("", 1)])
def test_waits_for_a_yes(grade, monkeypatch, reply, code):
    monkeypatch.setattr("builtins.input", lambda question: reply)
    assert grade()[0] == code
    assert RUN1.exists() == (code == 0)


def test_failed_call(grade, monkeypatch):
    set_replies(1, replies_to(1)[:2])
    assert grade() == (1, ["Calls: 15, judge: fake-1", NO_REPLY, left(4)])
    assert count_answers(RUN1) == [3, 2, 0]
    shutil.copy(EXAMPLE / FAKE, FAKE)
    assert grade() == (0, ["Calls: 10, judge: fake-1", left(0)])
    assert count_answers(RUN1) == [3, 3, 3]
    # Fails if grade still waits for a yes when there's nothing to ask.
    monkeypatch.setattr("builtins.input", None)
    assert grade() == (0, ["Calls: 0, judge: fake-1", left(0)])


@pytest.mark.parametrize("error", [KeyboardInterrupt, EOFError])
def test_stopped_before_the_start(grade, monkeypatch, error):
    def stop(question):
        raise error

    monkeypatch.setattr("builtins.input", stop)
    assert grade() == (1, ["Calls: 15, judge: fake-1", "", "Stopped", left(5)])
    monkeypatch.setattr("sys.argv", [*sys.argv, "--yes"])
    assert grade()[0] == 0


def test_stopped_while_saving(grade, monkeypatch):
    def write_half(path, text):
        path.write_bytes(text[:len(text) // 2].encode())
        raise KeyboardInterrupt

    set_replies(4, replies_to(4)[:2])
    grade()
    before = RUN3.read_text()
    shutil.copy(EXAMPLE / FAKE, FAKE)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", write_half)
        assert grade() == (1, ["Calls: 1, judge: fake-1", "", "Stopped", left(1)])
    assert RUN3.read_text() == before
    assert grade() == (0, ["Calls: 1, judge: fake-1", left(0)])


@pytest.mark.parametrize("change, name", [
    (lambda patch: edit(KEY, repo="example/other"), "the answer key"),
    (lambda patch: REVIEW1.write_text(REVIEW1.read_text() + "\n"), "the review"),
    (lambda patch: edit(FAKE, model="fake-2"), "the judge"),
    (lambda patch: edit(FAKE, model="fake-1-2026-08-01"), "the judge"),
    (lambda patch: patch.setattr("grader.saved.VERSION", VERSION + 1), "the judge"),
    (lambda patch: patch.setattr("grader.saved.text_fingerprint", lambda: "other"), "the judge"),
])
def test_something_changed(grade, monkeypatch, change, name):
    set_replies(3, [])
    grade()
    before = RUN1.read_text()
    shutil.copy(EXAMPLE / FAKE, FAKE)
    change(monkeypatch)
    assert grade() == (1, [f"{RUN1}: {name} has changed since the first answers were saved"])
    assert (RUN1.read_text(), RUN2.exists(), RUN3.exists()) == (before, False, False)


def test_bad_answers(grade):
    good = replies_to(3)
    bad = good[0] | {"quote": "not in the comment"}
    set_replies(3, [bad, bad, good[0], bad])
    assert grade() == (1, ["Calls: 15, judge: fake-1", NO_REPLY, left(2)])
    set_replies(3, [bad, bad, bad, good[1]])
    assert grade() == (0, ["Calls: 5, judge: fake-1", left(0)])
    assert load(RUN2)["questions"][0]["answers"] == [good[0], UNSURE, good[1]]


@pytest.mark.parametrize("refused_call", [1, 2, 3])
def test_refused_question_is_not_sent_again(grade, monkeypatch, refused_call):
    calls, ask = [], FakeJudge.ask

    def refuse(self, message):
        if "That can't be right." not in message:
            return ask(self, message)
        calls.append(message)
        if len(calls) == refused_call:
            return None, self.model, {}
        # The refusal has to win, even when the other answers come in later.
        time.sleep(0.05)
        return ask(self, message)

    monkeypatch.setattr(FakeJudge, "ask", refuse)
    sys.argv[-1] = "4"
    assert grade() == (0, ["Calls: 15, judge: fake-1", left(0, refused=1)])
    assert len(calls) == refused_call
    assert load(RUN1)["questions"][0]["answers"] == [REFUSED] * 3


def test_full_name_after_a_run_with_only_refusals(grade):
    for number in range(3):
        set_replies(number, [None])
    set_replies(3, [])
    assert grade() == (1, ["Calls: 15, judge: fake-1", NO_REPLY, left(2, refused=3)])
    assert load(RUN1)["answered_by"] is None
    edit(FAKE, model="fake-1-mini")
    assert grade() == (1, [f"{RUN1}: the judge has changed since the first answers were saved"])
    edit(FAKE, model="fake-1-2026-04-23")
    set_replies(3, [None])
    assert grade() == (0, ["Calls: 6, judge: fake-1-2026-04-23", left(0, refused=4)])


@pytest.mark.parametrize("asked, name", [
    ("fake-1", "fake-2"),
    ("fake-1", ""),
    ("fake-1", "fake-1-mini"),
    ("fake-1", "fake-1-mini-2026-04-23"),
    ("fake-1", "fake-1-2026-04-23-mini"),
    ("fake-1", "fake-1-6"),
    ("fake-1.5", "fake-1x5"),
    ("fake-1-2026-04-23", "fake-1"),
])
def test_another_model_answers(grade, monkeypatch, asked, name):
    edit(FAKE, model=asked)
    set_names(monkeypatch, repeat(name))
    assert grade() == (1, [f"Calls: 15, judge: {asked}", f"{name} answered instead of {asked}", left(5)])
    assert not RUN1.exists()


@pytest.mark.parametrize("name", ["fake-1-2026-04-23", "fake-1-20260423"])
def test_date_in_the_model_name(grade, monkeypatch, name):
    set_names(monkeypatch, repeat(name))
    assert grade() == (0, ["Calls: 15, judge: fake-1", left(0)])
    assert [load(path)["answered_by"] for path in (RUN1, RUN2, RUN3)] == [name] * 3


def test_date_changes(grade, monkeypatch):
    old, new = "fake-1-2026-04-23", "fake-1-2026-08-01"
    problem = f"{new} answered, but before that it was {old}"
    with monkeypatch.context() as patch:
        # The first run gets all of its answers before the date changes.
        set_names(patch, chain([old] * 9, repeat(new)))
        assert grade() == (1, ["Calls: 15, judge: fake-1", problem, left(2)])
        assert grade() == (1, ["Calls: 6, judge: fake-1", problem, left(2)])
        assert not RUN2.exists()
    edit(FAKE, model=old)
    assert grade() == (0, [f"Calls: 6, judge: {old}", left(0)])


def test_answers_with_different_dates(grade):
    grade()
    edit(RUN2, answered_by="fake-1-2026-04-23")
    problem = "answers: the answers are from different models, fake-1 and fake-1-2026-04-23"
    assert grade() == (1, [problem])


def test_new_code_for_every_call(grade, monkeypatch):
    messages = []
    ask = FakeJudge.ask
    monkeypatch.setattr(FakeJudge, "ask", lambda self, message: messages.append(message) or ask(self, message))
    grade()
    assert len({message.splitlines()[-1] for message in messages}) == 15


def test_problems_in_a_file(grade):
    edit(KEY, points=5, stars=1)
    assert grade() == (1, [f"{KEY}, points: is not a known field", f"{KEY}, stars: is not a known field"])


@pytest.mark.parametrize("path, content", [(FAKE, "{"), (RUN1, "{"), (FAKE, None)])
def test_unreadable_file(grade, path, content):
    path.unlink(missing_ok=True)
    if content:
        path.write_text(content)
    with pytest.raises(SystemExit, match=f"{path}: can't be read, "):
        grade()


def test_failed_call_works_later(grade, monkeypatch):
    calls, ask = count(1), FakeJudge.ask

    def fail_twice(self, message):
        if next(calls) <= 2:
            raise CallFailed
        return ask(self, message)

    monkeypatch.setattr(FakeJudge, "ask", fail_twice)
    assert grade() == (0, ["Calls: 15, judge: fake-1", left(0)])


@pytest.mark.parametrize("reply, answers, last_line", [
    # This one has no quote, so it's a good answer to every question.
    (json.dumps(replies_to(2)[1]), 1, left(5)),
    ("{}", 0, left(5)),
    (None, 3, left(4, refused=1)),
    (CallFailed(), 0, left(5)),
])
def test_no_new_calls_after_a_failure(grade, monkeypatch, reply, answers, last_line):
    calls, stop = count(1), threading.Event()

    def first_is_slow(self, message):
        if next(calls) > 1:
            raise CallFailed("No connection")
        stop.wait(5)
        if isinstance(reply, CallFailed):
            raise reply
        return reply, self.model, {}

    monkeypatch.setattr("grader.grade.Event", lambda: stop)
    monkeypatch.setattr(FakeJudge, "ask", first_is_slow)
    sys.argv[-1] = "2"
    assert grade() == (1, ["Calls: 15, judge: fake-1", "No connection", last_line])
    assert next(calls) - 1 == 4
    assert (sum(count_answers(RUN1)) if RUN1.exists() else 0) == answers


def test_four_calls_at_the_same_time(grade, monkeypatch):
    calls, running, most, ask = count(1), [], [], FakeJudge.ask
    four = threading.Barrier(4, timeout=2)

    def wait_for_the_others(self, message):
        running.append(message)
        most.append(len(running))
        if next(calls) <= 4:
            four.wait()
        running.remove(message)
        return ask(self, message)

    monkeypatch.setattr(FakeJudge, "ask", wait_for_the_others)
    # Without --parallel
    del sys.argv[-2:]
    assert grade() == (0, ["Calls: 15, judge: fake-1", left(0)])
    assert max(most) == 4


def test_ctrl_c_does_not_wait_for_running_calls(grade):
    script = """
import itertools, signal, sys, time
from grader.__main__ import main
from grader.judges import FakeJudge

calls, ask = itertools.count(1), FakeJudge.ask

def ask_five(self, message):
    if next(calls) > 5:
        time.sleep(30)
    return ask(self, message)

FakeJudge.ask = ask_five
# Otherwise it ignores Ctrl+C when the tests run in the background.
signal.signal(signal.SIGINT, signal.default_int_handler)
sys.exit(main())
"""
    command = [sys.executable, "-c", script, *sys.argv[1:-1], "4", "--yes"]
    run = subprocess.Popen(command, env={"PYTHONPATH": str(PROJECT)}, stdout=subprocess.PIPE, text=True)
    while not any(Path("answers").glob("*.json")) and run.poll() is None:
        time.sleep(0.01)
    run.send_signal(signal.SIGINT)
    assert "\nStopped\nQuestions left: " in run.communicate(timeout=5)[0]
    saved = sum(sum(count_answers(path)) for path in Path("answers").glob("*.json"))
    assert grade() == (0, [f"Calls: {15 - saved}, judge: fake-1", left(0)])


def test_no_new_calls_after_ctrl_c(grade, monkeypatch):
    calls, stop, ask = count(1), threading.Event(), FakeJudge.ask

    def second_is_slow(self, message):
        if next(calls) == 2:
            stop.wait(5)
        return ask(self, message)

    def press_ctrl_c(path, text):
        raise KeyboardInterrupt

    monkeypatch.setattr("grader.grade.Event", lambda: stop)
    monkeypatch.setattr(FakeJudge, "ask", second_is_slow)
    monkeypatch.setattr(Path, "write_text", press_ctrl_c)
    assert grade() == (1, ["Calls: 15, judge: fake-1", "", "Stopped", left(5)])
    for thread in threading.enumerate():
        if thread is not threading.main_thread():
            thread.join()
    assert next(calls) - 1 <= 2


def test_control_characters_in_an_error(grade, monkeypatch):
    def fail(self, message):
        raise JudgeError("Can't read this: \x1b[2J")

    monkeypatch.setattr(FakeJudge, "ask", fail)
    assert grade()[1][1] == "Can't read this: [2J"


def test_error_in_a_thread(grade, monkeypatch):
    monkeypatch.setattr(FakeJudge, "ask", lambda self, message: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        grade()
