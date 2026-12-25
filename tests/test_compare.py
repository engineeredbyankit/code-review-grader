import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from grader.__main__ import main
from grader.question import VERSION, build_message, printable, text_fingerprint
from grader.saved import finished_runs, new_answers, new_labels

EXAMPLE = Path(__file__).parent.parent / "example"
KEY = Path("keys/C01.json")
REVIEW1 = Path("reviews/C01-R1-run1.json")
ANSWERS1 = Path("answers/C01-R1-run1-answers.json")
ANSWERS2 = Path("answers/C01-R1-run2-answers.json")
ANSWERS3 = Path("answers/C01-R1-run3-answers.json")
LABELS1 = Path("labels/C01-R1-run1-labels.json")
LABELS2 = Path("labels/C01-R1-run2-labels.json")
OLD, NEW = "fake-1-2026-04-23", "fake-1-2026-08-01"
JUDGE = f"Judge: fake-1, instructions version {VERSION}"

YES = {"reason": "It fits.", "quote": "", "answer": "yes", "why_not": None, "says_why": True}
NO = {"reason": "It doesn't fit.", "quote": "", "answer": "no", "why_not": "different", "says_why": None}
VAGUE = NO | {"why_not": "vague"}
# The judge's 3 answers and the person's label
BOTH_YES = [YES] * 3, YES
BOTH_NO = [NO] * 3, NO
GENEROUS = [YES] * 3, NO
STRICT = [NO] * 3, YES
LEFT_OPEN = [YES, NO, YES], YES
NO_LABEL = [YES] * 3, None
NO_ANSWER = [YES] * 2, YES


@pytest.fixture
def compare(tmp_path, monkeypatch, capsys):
    """Runs compare on a copy of the example, and returns the exit code and the printed lines."""
    shutil.copytree(EXAMPLE, tmp_path, dirs_exist_ok=True)
    (tmp_path / "answers").mkdir()
    (tmp_path / "labels").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("grader.compare.token_hex", lambda size: "1234")

    def run():
        folders = ["--keys", "keys", "--reviews", "reviews", "--answers", "answers", "--labels", "labels"]
        monkeypatch.setattr("sys.argv", ["grader", "compare", *folders])
        return main(), capsys.readouterr().out.splitlines()

    return run


def load(path):
    return json.loads(path.read_text())


def edit(path, **fields):
    path.write_text(json.dumps(load(path) | fields))


def edit_judge(path, **fields):
    edit(path, judge=load(path)["judge"] | fields)


def write_run(number, *pairs):
    """Writes the review of a run with one comment for each pair, and both of its saved files."""
    path = Path(f"reviews/C01-R1-run{number}.json")
    comment = load(REVIEW1)["comments"][0]
    edit(path, comments=[comment | {"id": f"c{n}"} for n in range(1, len(pairs) + 1)])
    run = finished_runs({KEY: load(KEY)}, {path: load(path)})[0]
    answers = new_answers(run, SimpleNamespace(model="fake-1", settings={})) | {"answered_by": "fake-1"}
    labels = new_labels(run)
    for question, label, (given, person) in zip(answers["questions"], labels["questions"], pairs):
        question["answers"], label["label"] = given, person
    Path(f"answers/{run['name']}-answers.json").write_text(json.dumps(answers))
    Path(f"labels/{run['name']}-labels.json").write_text(json.dumps(labels))


def numbers(name, match, kappa, generous=0, strict=0, left=0):
    return [
        f"{name}: {match} match, kappa {kappa}",
        f"  Too generous: {generous}",
        f"  Too strict: {strict}",
        f"  Left for a person: {left}",
    ]


@pytest.mark.parametrize("pairs, expected", [
    ([BOTH_YES] * 10 + [BOTH_NO] * 33 + [GENEROUS, STRICT], numbers("Answers", "43 of 45", "0.88", 1, 1)),
    ([STRICT] * 10 + [BOTH_NO] * 90, numbers("Answers", "90 of 100", "0.00", strict=10)),
    ([BOTH_NO] * 5, numbers("Answers", "5 of 5", "can't be worked out")),
    ([BOTH_YES, BOTH_NO, LEFT_OPEN, LEFT_OPEN], numbers("Answers", "2 of 2", "1.00", left=2)),
    ([BOTH_YES, ([VAGUE] * 3, NO), ([NO] * 3, VAGUE)], numbers("Answers", "3 of 3", "1.00")),
    ([BOTH_YES, BOTH_NO, NO_LABEL, NO_ANSWER], numbers("Answers", "2 of 2", "1.00")),
])
def test_answers(compare, pairs, expected):
    write_run(1, *pairs)
    code, lines = compare()
    start = lines.index(JUDGE) + 2
    assert (code, lines[start:start + 4]) == (0, expected)


@pytest.mark.parametrize("runs, expected", [
    ([[GENEROUS]], numbers("Results", "0 of 1", "0.00", generous=1)),
    # Both caught it, but with different comments.
    ([[GENEROUS, STRICT]], numbers("Results", "1 of 1", "can't be worked out")),
    # Close for the judge, missed for the person
    ([[([VAGUE] * 3, NO)]], numbers("Results", "1 of 1", "can't be worked out")),
    ([[BOTH_YES, LEFT_OPEN]], numbers("Results", "1 of 1", "can't be worked out")),
    ([[BOTH_NO, LEFT_OPEN]], numbers("Results", "0 of 0", "can't be worked out", left=1)),
    ([[BOTH_YES, NO_LABEL]], numbers("Results", "0 of 0", "can't be worked out")),
    ([[BOTH_YES, NO_ANSWER]], numbers("Results", "0 of 0", "can't be worked out")),
    ([[GENEROUS], [STRICT], [BOTH_YES]], numbers("Results", "1 of 3", "-0.50", 1, 1)),
])
def test_results(compare, runs, expected):
    for number, pairs in enumerate(runs, 1):
        write_run(number, *pairs)
    code, lines = compare()
    start = lines.index(JUDGE) + 6
    assert (code, lines[start:start + 4]) == (0, expected)


def test_mismatch(compare):
    three = [YES | {"reason": "One"}, YES | {"reason": "Two\x1b[2J"}, YES | {"reason": "Three"}]
    write_run(1, BOTH_YES, (three, VAGUE), LEFT_OPEN)
    _, lines = compare()
    message = build_message(load(KEY)["issues"][0], load(REVIEW1)["comments"][1], "1234")
    assert "\n".join(lines).startswith(f"""\
C01-R1-run1 C01-1 c2
The judge says yes, the person says no.

{message}

The judge's reasons:
- One
- Two[2J
- Three

Judge: """)


def test_after_label_and_grade(compare, monkeypatch, capsys):
    replies = iter("n53" "n53" "n53" "n4" "yy")
    monkeypatch.setattr("builtins.input", lambda question: next(replies))
    folders = ["--keys", "keys", "--reviews", "reviews"]
    monkeypatch.setattr("sys.argv", ["grader", "label", *folders, "--labels", "labels"])
    main()
    fake = ["--fake", "fake/answers.json", "--yes"]
    monkeypatch.setattr("sys.argv", ["grader", "grade", *folders, "--answers", "answers", *fake])
    main()
    capsys.readouterr()
    code, lines = compare()
    assert (code, lines[:2]) == (0, ["C01-R1-run1 C01-1 c1", "The judge says yes, the person says no."])
    assert lines[-10:] == [
        *numbers("Answers", "4 of 5", "0.55", generous=1),
        *numbers("Results", "2 of 3", "0.40", generous=1),
        "Changed labels: 0",
        "Labels without an answer from the judge: 0",
    ]


def test_practice(compare):
    write_run(1, GENEROUS)
    write_run(2, STRICT, BOTH_NO)
    edit(LABELS2, practice=True)
    _, lines = compare()
    assert [line for line in lines if line.startswith("C01-R1")] == [
        "C01-R1-run1 C01-1 c1", "C01-R1-run2 C01-1 c1 (practice)",
    ]
    end = ["Changed labels: 0", "Labels without an answer from the judge: 0"]
    assert lines[-22:] == [
        *numbers("Answers", "0 of 1", "0.00", generous=1),
        *numbers("Results", "0 of 1", "0.00", generous=1),
        *end,
        "",
        "Practice files",
        *numbers("Answers", "1 of 2", "0.00", strict=1),
        *numbers("Results", "0 of 1", "0.00", strict=1),
        *end,
    ]


def test_changed_and_waiting_labels(compare):
    write_run(1, BOTH_YES, BOTH_YES, BOTH_NO, NO_ANSWER)
    write_run(2, BOTH_YES, BOTH_YES)
    ANSWERS2.unlink()
    questions = load(LABELS1)["questions"]
    questions[0]["old_labels"] = [{"label": NO, "reason": "I misread it"}, {"label": VAGUE, "reason": "Again"}]
    questions[2]["old_labels"] = [{"label": YES, "reason": "I misread it"}]
    # A comment that was sorted again has nothing to do with the judge.
    comments = load(LABELS1)["comments"]
    comments[0]["old_labels"] = [{"label": "real", "reason": "I misread it"}]
    edit(LABELS1, questions=questions, comments=comments)
    assert compare()[1][-2:] == ["Changed labels: 2", "Labels without an answer from the judge: 3"]


def write_judges(judges):
    for number, (asked, answered) in enumerate(judges, 1):
        write_run(number, BOTH_YES)
        path = Path(f"answers/C01-R1-run{number}-answers.json")
        edit_judge(path, model=asked)
        edit(path, answered_by=answered)


@pytest.mark.parametrize("judges, name", [
    ([("fake-1", OLD), (OLD, OLD)], OLD),
    ([("fake-1", None), ("fake-1", OLD)], OLD),
    ([(OLD, OLD), ("fake-1", None)], OLD),
    ([("fake-1", OLD), (OLD, None)], OLD),
    ([("fake-1", None), ("fake-1", None)], "fake-1"),
])
def test_same_judge(compare, judges, name):
    write_judges(judges)
    code, lines = compare()
    assert (code, lines[0]) == (0, f"Judge: {name}, instructions version {VERSION}")


@pytest.mark.parametrize("judges, last, difference", [
    ([("fake-1", OLD), ("fake-1", NEW)], ANSWERS2, f"model {NEW} instead of {OLD}"),
    ([("fake-1", OLD), ("fake-1-mini", None)], ANSWERS2, f"model fake-1-mini instead of {OLD}"),
    ([("fake-1", OLD), (NEW, None)], ANSWERS2, f"model {NEW} instead of {OLD}"),
    # The first file fits both of the others, but these two don't fit each other.
    ([("fake-1", None), ("fake-1", OLD), ("fake-1", NEW)], ANSWERS3, f"model {NEW} instead of {OLD}"),
])
def test_another_model(compare, judges, last, difference):
    write_judges(judges)
    assert compare() == (1, [f"{last}: another judge than in {ANSWERS1}, {difference}"])


@pytest.mark.parametrize("part, value, other", [
    ("settings", {"effort": "high"}, {}),
    ("instructions_version", VERSION + 1, VERSION),
    ("instructions_fingerprint", "other", text_fingerprint()),
])
def test_another_judge(compare, part, value, other):
    write_judges([("fake-1", "fake-1"), ("fake-1", "fake-1")])
    edit_judge(ANSWERS2, **{part: value})
    assert compare() == (1, [f"{ANSWERS2}: another judge than in {ANSWERS1}, {part} {value} instead of {other}"])


def test_settings(compare):
    write_run(1, BOTH_YES)
    edit_judge(ANSWERS1, settings={"effort": "medium", "temperature": 0})
    assert compare()[1][0] == f"Judge: fake-1, effort medium, temperature 0, instructions version {VERSION}"


@pytest.mark.parametrize("missing", [[ANSWERS1], [LABELS1], [ANSWERS1, LABELS1]])
def test_nothing_to_compare(compare, missing):
    write_run(1, BOTH_YES)
    for path in missing:
        path.unlink()
    assert compare() == (1, ["There's no run yet with both labels and answers from the judge"])


@pytest.mark.parametrize("path, part", [(KEY, "the answer key"), (REVIEW1, "the review")])
def test_something_changed(compare, path, part):
    write_run(1, BOTH_YES)
    path.write_text(path.read_text() + "\n")
    assert compare() == (1, [
        f"{ANSWERS1}: {part} has changed since the first answers were saved",
        f"{LABELS1}: {part} has changed since the first labels were saved",
    ])


def test_control_characters(compare):
    comments = load(REVIEW1)["comments"]
    comments[0]["text"] = "\x1b[2JGone\x08"
    edit(REVIEW1, comments=comments)
    write_run(1, GENEROUS)
    screen = "\n".join(compare()[1])
    assert "\n[2JGone\n" in screen
    assert printable(screen) == screen


def test_problems_in_a_file(compare):
    edit(KEY, points=5, stars=1)
    assert compare() == (1, [f"{KEY}, points: is not a known field", f"{KEY}, stars: is not a known field"])
