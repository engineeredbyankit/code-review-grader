import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from grader.__main__ import main
from grader.label import REASONS, RULES
from grader.question import INSTRUCTIONS, build_message, printable

EXAMPLE = Path(__file__).parent.parent / "example"
KEY = Path("keys/C01.json")
REVIEW1 = Path("reviews/C01-R1-run1.json")
REVIEW2 = Path("reviews/C01-R1-run2.json")
RUN1 = Path("labels/C01-R1-run1-labels.json")
RUN2 = Path("labels/C01-R1-run2-labels.json")
RUN3 = Path("labels/C01-R1-run3-labels.json")
ANSWERS1 = Path("answers/C01-R1-run1-answers.json")
ANSWERS2 = Path("answers/C01-R1-run2-answers.json")

YES = {"answer": "yes", "why_not": None, "says_why": True}
BARE_YES = {"answer": "yes", "why_not": None, "says_why": False}
DIFFERENT = {"answer": "no", "why_not": "different", "says_why": None}
VAGUE = {"answer": "no", "why_not": "vague", "says_why": None}
# Everything a person types for the example: c1, c2 and c3 in run 1, then run 2 and run 3
REPLIES = "yn" "n53" "n53" "n4" "yy"
ALL_LABELS = [[BARE_YES, DIFFERENT, DIFFERENT, None, "other", "other"], [VAGUE, None], [YES, None]]


@pytest.fixture
def label(tmp_path, monkeypatch, capsys):
    """Runs label on a copy of the example, types the replies and then Ctrl+C. Returns the exit code and the screen."""
    shutil.copytree(EXAMPLE, tmp_path, dirs_exist_ok=True)
    (tmp_path / "labels").mkdir()
    (tmp_path / "answers").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("grader.label.token_hex", lambda size: "1234")

    def run(replies, *options):
        replies = iter(replies)

        def type_next(question):
            print(question, end="")
            reply = next(replies, KeyboardInterrupt)
            if reply in (KeyboardInterrupt, EOFError):
                raise reply
            print(reply)
            return reply

        folders = ["--keys", "keys", "--reviews", "reviews", "--labels", "labels"]
        monkeypatch.setattr("sys.argv", ["grader", "label", *folders, *options])
        monkeypatch.setattr("builtins.input", type_next)
        return main(), capsys.readouterr().out

    return run


@pytest.fixture
def judge(label, monkeypatch, capsys):
    """Saves the fake judge's answers to the example. For c1 in run 1, it can't make up its mind."""
    folders = ["--keys", "keys", "--reviews", "reviews", "--answers", "answers"]
    monkeypatch.setattr("sys.argv", ["grader", "grade", *folders, "--fake", "fake/answers.json", "--yes"])
    main()
    capsys.readouterr()
    questions = load(ANSWERS1)["questions"]
    questions[0]["answers"][0] |= DIFFERENT
    edit(ANSWERS1, questions=questions)


def load(path):
    return json.loads(path.read_text())


def edit(path, **fields):
    path.write_text(json.dumps(load(path) | fields))


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def labels(path):
    """Returns the labels of all questions, and after them how the comments were sorted."""
    return [item["label"] for item in load(path)["questions"] + load(path)["comments"]]


def all_labels():
    return [labels(path) for path in (RUN1, RUN2, RUN3)]


def test_example(label):
    code, screen = label(REPLIES)
    assert (code, screen.splitlines()[-1]) == (0, "Still open: 0")
    assert all_labels() == ALL_LABELS
    assert load(RUN2) == {
        "change_id": "C01",
        "reviewer": "R1",
        "run": 2,
        "answer_key_fingerprint": fingerprint(KEY),
        "review_fingerprint": fingerprint(REVIEW2),
        "practice": False,
        "questions": [{"issue": "C01-1", "comment": "c1", "label": VAGUE, "old_labels": []}],
        "comments": [{"comment": "c1", "label": None, "old_labels": []}],
    }


def test_screen(label):
    _, screen = label("n5")
    message = build_message(load(KEY)["issues"][0], load(REVIEW1)["comments"][0], "1234")
    assert f"\nStill open: 5\n\nC01-R1-run1 C01-1 c1\n\n{message}\n\nDoes the comment" in screen
    assert """
Still open: 5

C01-R1-run1 c1

Where it sits: shop/tax.py, after the change, lines 20 to 20
COMMENT-1234
A 100 euro order gets 2 euros of tax. That can't be right.
COMMENT-1234

1  real""" in screen


def test_rules(label):
    _, screen = label(REPLIES)
    assert screen.startswith(RULES)
    assert screen.count(RULES) == 1
    assert "\nWhy not? Pick the first reason that fits (1/2/3/4/5/s) 5\n" in screen
    assert label("s", "--again", "C01-R1-run1", "C01-1", "c1")[1].startswith(RULES)


def test_same_rules_as_the_judge():
    # Only the line breaks are different, and a few words around the rules.
    general, three_rules, hints, cause = [" ".join(part.split()) for part in RULES.split("\n\n")]
    parts = [" ".join(part.split()) for part in INSTRUCTIONS.split("\n\n")]
    assert general == parts[1]
    assert three_rules == parts[3].replace('Answer "yes" only', "A comment describes the issue only")
    judge_hints, _, judge_cause = parts[4].partition(' - Set "says_why" to true if')
    assert hints == judge_hints
    assert cause.partition("It doesn't if it ")[2] == judge_cause.partition("Set it to false if it ")[2]
    assert "\n".join(f'- "{name}": {text}.' for name, text in REASONS.items()) in INSTRUCTIONS


@pytest.mark.parametrize("typed, saved, left", [
    (0, 0, 5), (1, 0, 5), (2, 2, 4), (3, 2, 4), (4, 4, 4), (5, 5, 3), (8, 8, 2), (9, 8, 2), (10, 10, 1), (11, 10, 1),
])
def test_stop_and_go_on(label, typed, saved, left):
    code, screen = label(REPLIES[:typed])
    assert code == 1
    assert screen.endswith(f"\nStopped\n\nStill open: {left}\n")
    assert RUN1.exists() == (saved > 0)
    assert label(REPLIES[saved:])[0] == 0
    assert all_labels() == ALL_LABELS


def test_end_of_input(label):
    assert label(["y", EOFError])[1].endswith("\nStopped\n\nStill open: 5\n")


def test_stopped_while_saving(label, monkeypatch):
    def press_ctrl_c(path, text):
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_text", press_ctrl_c)
    assert label("yn")[1].endswith("\nStopped\n\nStill open: 5\n")


def test_skip(label):
    # c1 right away, c2 at the reason, c3 before it's sorted, run 2 after a yes
    code, screen = label("s" "ns" "n5s" "ys" "yy")
    assert code == 1
    counts = [line for line in screen.splitlines() if line.startswith("Still open")]
    assert counts == ["Still open: 5"] * 6 + ["Still open: 4"]
    assert label("yn" "n53" "3" "n4")[0] == 0
    assert all_labels() == ALL_LABELS


@pytest.mark.parametrize("replies, question, comment", [
    ("yy", YES, None),
    ("yn", BARE_YES, None),
    ("n1", DIFFERENT | {"why_not": "wrong_cause"}, None),
    ("n2", DIFFERENT | {"why_not": "said_fine"}, None),
    ("n3", DIFFERENT | {"why_not": "unclear_place"}, None),
    ("n4", VAGUE, None),
    ("n51", DIFFERENT, "real"),
    ("n52", DIFFERENT, "false"),
    ("n53", DIFFERENT, "other"),
    (["", "x", "yn", "1", " N ", "0", "6", "y", "5", "4", "r", "1"], DIFFERENT, "real"),
])
def test_letters_and_numbers(label, replies, question, comment):
    _, screen = label(replies)
    assert labels(RUN1) == [question, None, None, comment, None, None]
    assert ("What is this comment?" in screen) == (comment is not None)


def test_reply_that_cannot_be_used(label):
    _, screen = label(["yes", "n", "5, 3", "5", "", "3"])
    assert labels(RUN1) == [DIFFERENT, None, None, "other", None, None]
    assert [line for line in screen.splitlines() if line.startswith("That")] == [
        "That doesn't work here and wasn't saved. Type only one of these: y, n or s",
        "That doesn't work here and wasn't saved. Type only one of these: 1, 2, 3, 4, 5 or s",
        "That doesn't work here and wasn't saved. Type only one of these: 1, 2, 3 or s",
    ]


def test_change_a_label(label):
    question = "--again", "C01-R1-run1", "C01-1", "c1"
    label(REPLIES)
    code, screen = label(["n", "4", "", " ", " I read it again "], *question)
    assert (code, screen.count("\nThe reason can't be empty. Type a few words.\n")) == (0, 2)
    label(["y", "y", "It says why"], *question)
    label(["1", "It really is a problem"], "--again", "C01-R1-run1", "c2")
    saved = load(RUN1)
    assert saved["questions"][0]["label"] == YES
    assert saved["questions"][0]["old_labels"] == [
        {"label": BARE_YES, "reason": "I read it again"},
        {"label": VAGUE, "reason": "It says why"},
    ]
    assert saved["comments"][1] == {
        "comment": "c2", "label": "real", "old_labels": [{"label": "other", "reason": "It really is a problem"}],
    }


@pytest.mark.parametrize("replies, last_lines", [
    ("s", "The label stays as it is\n\nStill open: 0\n"),
    ("n4", "\nStopped\n\nStill open: 0\n"),
    ("yn", "(y/n/s) n\n\nStill open: 0\n"),
])
def test_label_stays(label, replies, last_lines):
    label(REPLIES)
    before = RUN1.read_text()
    assert label(replies, "--again", "C01-R1-run1", "C01-1", "c1")[1].endswith(last_lines)
    assert RUN1.read_text() == before


def test_practice(label):
    label(REPLIES)
    assert label("", "--practice", "C01-R1-run2") == (0, f"{RUN2} is practice now\n")
    assert [load(path)["practice"] for path in (RUN1, RUN2, RUN3)] == [False, True, False]
    assert all_labels() == ALL_LABELS


@pytest.mark.parametrize("options, problem", [
    (["--again", "C01-R1-run1", "C01-1", "c9"], "There's no label for C01-R1-run1 C01-1 c9"),
    (["--again", "C01-R1-run1", "C01-1", "c2"], "There's no label for C01-R1-run1 C01-1 c2"),
    (["--again", "C01-R1-run1", "c1"], "There's no label for C01-R1-run1 c1"),
    (["--practice", "C01-R1-run2"], "There are no labels for C01-R1-run2"),
])
def test_no_such_label(label, options, problem):
    label("yn")
    with pytest.raises(SystemExit, match=problem):
        label("", *options)


def test_no_hint_from_the_judge(label):
    before = label(REPLIES)
    for run in 1, 2, 3:
        Path(f"labels/C01-R1-run{run}-labels.json").unlink()
        # Can't be read, so label would stop with an error if it opened one of these.
        Path(f"labels/C01-R1-run{run}-answers.json").write_text("{")
        Path(f"answers/C01-R1-run{run}-answers.json").write_text("{")
    assert label(REPLIES) == before


def test_what_the_judge_left_open(label, judge):
    code, screen = label("n5" "1" "2" "3", "--answers", "answers")
    assert (code, screen.splitlines()[-1]) == (0, "Still open: 0")
    assert labels(RUN1) == [DIFFERENT, None, None, "real", "false", "other"]
    assert not RUN2.exists() and not RUN3.exists()
    reasons = [answer["reason"] for question in load(ANSWERS1)["questions"] for answer in question["answers"]]
    assert not any(reason in screen for reason in reasons)


def test_judge_is_not_done(label, judge):
    questions = load(ANSWERS1)["questions"]
    questions[2]["answers"].pop()
    edit(ANSWERS1, questions=questions)
    ANSWERS2.unlink()
    code, screen = label("", "--answers", "answers")
    assert (code, screen.splitlines()) == (1, [
        f"{ANSWERS1}: the judge hasn't answered everything yet",
        f"{ANSWERS2}: the judge hasn't answered everything yet",
    ])


@pytest.mark.parametrize("path, part", [(KEY, "the answer key"), (REVIEW1, "the review")])
def test_something_changed(label, judge, path, part):
    label("yn")
    path.write_text(path.read_text() + "\n")
    assert label("") == (1, f"{RUN1}: {part} has changed since the first labels were saved\n")
    RUN1.unlink()
    code, screen = label("", "--answers", "answers")
    assert (code, screen.splitlines()[0]) == (1, f"{ANSWERS1}: {part} has changed since the first answers were saved")


def test_control_characters(label):
    comments = load(REVIEW1)["comments"]
    comments[0]["text"] = "Fine.\x1b[2J\x1b[1;1H\rNo, \x08\u202ewrong."
    edit(REVIEW1, comments=comments)
    _, screen = label("n5")
    assert screen.count("\nFine.[2J[1;1H No, wrong.\n") == 2
    assert printable(screen) == screen


def test_two_issues(label):
    issue = load(KEY)["issues"][0]
    edit(KEY, issues=[issue, issue | {"id": "C01-2"}])
    _, screen = label("yn" "n5" "n5" "n5" "3")
    names = [line.removeprefix("C01-R1-run1 ") for line in screen.splitlines() if line.startswith("C01-R1")]
    assert names == ["C01-1 c1", "C01-2 c1", "C01-1 c2", "C01-2 c2", "c2", "C01-1 c3"]


def test_change_without_issues(label):
    edit(KEY, issues=[])
    assert label("1233", "--answers", "answers")[0] == 1
    assert label("3")[0] == 0
    assert all_labels() == [["real", "false", "other"], ["other"], ["other"]]


@pytest.mark.parametrize("fields", [{"finished": False}, {"comments": []}])
def test_nothing_to_label_in_a_run(label, fields):
    edit(REVIEW2, **fields)
    assert label("yn" "n53" "n53" "yy")[0] == 0
    assert not RUN2.exists()


def test_problems_in_a_file(label):
    edit(KEY, points=5, stars=1)
    assert label("") == (1, f"{KEY}, points: is not a known field\n{KEY}, stars: is not a known field\n")
