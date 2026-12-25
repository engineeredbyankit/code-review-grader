import pytest

from grader.scoring import combine_runs, on_listed_place, score_run

ISSUE = {
    "id": "C01-1",
    "places": [
        {"file": "shop/tax.py", "version": "after", "start_line": 20, "end_line": 21},
        {"file": "shop/cart.py", "version": "after", "start_line": 5, "end_line": 5},
    ],
}
ON_LINE = {"id": "c1", "file": "shop/tax.py", "version": "after", "start_line": 20, "end_line": 20}
GENERAL = {"id": "c2", "file": None, "version": None, "start_line": None, "end_line": None}

YES = {"answer": "yes", "why_not": None, "says_why": True}
BARE_YES = {"answer": "yes", "why_not": None, "says_why": False}
UNSURE = {"answer": "unsure", "why_not": None, "says_why": None}
DIFFERENT = {"answer": "no", "why_not": "different", "says_why": None}
VAGUE = {"answer": "no", "why_not": "vague", "says_why": None}
WRONG_CAUSE = {"answer": "no", "why_not": "wrong_cause", "says_why": None}


@pytest.mark.parametrize("file, version, start, end, expected", [
    ("shop/tax.py", "after", 17, 17, True),
    ("shop/tax.py", "after", 16, 16, False),
    ("shop/tax.py", "after", 24, 24, True),
    ("shop/tax.py", "after", 25, 25, False),
    ("shop/tax.py", "after", 10, 30, True),
    ("shop/tax.py", "before", 20, 20, False),
    ("shop/tax.py", None, None, None, False),
    ("shop/cart.py", "after", 5, 5, True),
    ("shop/cart.py", "after", 20, 20, False),
])
def test_on_listed_place(file, version, start, end, expected):
    comment = {"file": file, "version": version, "start_line": start, "end_line": end}
    assert on_listed_place(comment, ISSUE) == expected


@pytest.mark.parametrize("answers, result, verdict", [
    ([YES, YES, YES], "caught", "yes"),
    ([YES, YES, DIFFERENT], "needs a person", "needs a person"),
    ([DIFFERENT, DIFFERENT, UNSURE], "needs a person", "needs a person"),
    ([VAGUE, VAGUE, DIFFERENT], "close", "vague"),
    ([WRONG_CAUSE, VAGUE, VAGUE], "close", "vague"),
    ([DIFFERENT, VAGUE, WRONG_CAUSE], "close", "vague"),
    ([VAGUE, DIFFERENT, DIFFERENT], "missed", "no"),
])
def test_one_comment(answers, result, verdict):
    results, _ = score_run({"issues": [ISSUE]}, {"comments": [ON_LINE]}, {("C01-1", "c1"): answers}, {})
    assert results["C01-1"]["result"] == result
    assert results["C01-1"]["verdicts"] == {"c1": verdict}


@pytest.mark.parametrize("on_line, general, result, notes, unlisted", [
    ([YES] * 3, [YES, YES, DIFFERENT], "caught", [], []),
    ([YES, YES, DIFFERENT], [VAGUE] * 3, "needs a person", [], []),
    ([BARE_YES] * 3, [YES] * 3, "caught", [], []),
    ([BARE_YES, BARE_YES, YES], [DIFFERENT] * 3, "caught", ["didn't say why"], ["c2"]),
    ([BARE_YES, YES, YES], [DIFFERENT] * 3, "caught", [], ["c2"]),
    ([DIFFERENT] * 3, [YES] * 3, "caught", ["not on the listed lines"], ["c1"]),
    ([VAGUE] * 3, [DIFFERENT] * 3, "close", [], ["c2"]),
    ([VAGUE, DIFFERENT, DIFFERENT], [DIFFERENT] * 3, "missed", [], ["c1", "c2"]),
])
def test_two_comments(on_line, general, result, notes, unlisted):
    answers = {("C01-1", "c1"): on_line, ("C01-1", "c2"): general}
    results, found = score_run({"issues": [ISSUE]}, {"comments": [ON_LINE, GENERAL]}, answers, {})
    assert (results["C01-1"]["result"], results["C01-1"]["notes"], found) == (result, notes, unlisted)


@pytest.mark.parametrize("answers, label, result, notes", [
    ([YES] * 3, DIFFERENT, "missed", []),
    ([DIFFERENT] * 3, VAGUE, "close", []),
    ([YES, YES, DIFFERENT], BARE_YES, "caught", ["didn't say why"]),
])
def test_label_beats_the_judge(answers, label, result, notes):
    question = "C01-1", "c1"
    results, _ = score_run({"issues": [ISSUE]}, {"comments": [ON_LINE]}, {question: answers}, {question: label})
    assert (results["C01-1"]["result"], results["C01-1"]["notes"]) == (result, notes)


def test_two_issues():
    key = {"issues": [ISSUE, ISSUE | {"id": "C01-2"}]}
    answers = {
        ("C01-1", "c1"): [YES] * 3, ("C01-2", "c1"): [YES] * 3,
        ("C01-1", "c2"): [DIFFERENT] * 3, ("C01-2", "c2"): [VAGUE] * 3,
    }
    results, unlisted = score_run(key, {"comments": [ON_LINE, GENERAL]}, answers, {})
    assert [result["result"] for result in results.values()] == ["caught", "caught"]
    assert unlisted == []


def test_run_without_comments():
    results, unlisted = score_run({"issues": [ISSUE]}, {"comments": []}, {}, {})
    assert (results["C01-1"]["result"], unlisted) == ("missed", [])


def test_change_without_known_issues():
    assert score_run({"issues": []}, {"comments": [ON_LINE, GENERAL]}, {}, {}) == ({}, ["c1", "c2"])


@pytest.mark.parametrize("results, overall, caught", [
    (["caught", "caught", "missed"], "caught", 2),
    (["caught", "missed", "close"], "not caught", 1),
    (["caught", "caught", "missed", "close"], "not caught", 2),
    (["caught", "caught", "needs a person"], "needs a person", 2),
    (["caught", "caught"], "not enough runs", 2),
    (["caught", "needs a person"], "not enough runs", 1),
    ([], "not enough runs", 0),
])
def test_combine_runs(results, overall, caught):
    assert combine_runs(results) == {"result": overall, "caught": caught, "runs": len(results)}
