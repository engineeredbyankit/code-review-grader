import json
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

import pytest

from grader.__main__ import main
from grader.question import VERSION
from grader.saved import finished_runs, new_answers, new_labels, save

EXAMPLE = Path(__file__).parent.parent / "example"
KEY = json.loads((EXAMPLE / "keys/C01.json").read_text())
REVIEW = json.loads((EXAMPLE / "reviews/C01-R1-run1.json").read_text())
FOLDERS = ["--keys", "keys", "--reviews", "reviews", "--answers", "answers", "--labels", "labels"]
REPORT = ["report", *FOLDERS, "--reports", "reports", "--reviewer", "R1"]
ANSWERS1 = Path("answers/C01-R1-run1-answers.json")
OLD, NEW = "fake-1-2026-04-23", "fake-1-2026-08-01"

YES = {"reason": "It fits.", "quote": "", "answer": "yes", "why_not": None, "says_why": True}
NO = {"reason": "It doesn't fit.", "quote": "", "answer": "no", "why_not": "different", "says_why": None}
VAGUE = NO | {"why_not": "vague"}
# The judge's 3 answers and the person's label
CAUGHT = [YES] * 3, None
NO_REASON = [YES | {"says_why": False}] * 3, None
CLOSE = [VAGUE] * 3, None
WRONG_CAUSE = [NO | {"why_not": "wrong_cause"}] * 3, None
MISSED = [NO] * 3, None
LEFT_OPEN = [YES, NO, YES], None
ONLY_TWO = [YES] * 2, None
BOTH_YES = [YES] * 3, YES
BOTH_NO = [NO] * 3, NO
NO_LINES = {"version": None, "start_line": None, "end_line": None}
PROBLEM = r"TAX\_RATE is typed as 0.02, which is 2%. The tax is 20%, so it should be 0.20."


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """Runs a command in a folder with one answer key, and returns the exit code and the printed lines."""
    monkeypatch.chdir(tmp_path)
    for folder in "keys", "reviews", "answers", "labels", "reports":
        Path(folder).mkdir()
    write_key("C01", "high")

    def start(*arguments):
        monkeypatch.setattr("sys.argv", ["grader", *arguments])
        return main(), capsys.readouterr().out.splitlines()

    return start


@pytest.fixture
def report(run):
    """Writes the report for R1, and returns the Markdown."""
    def write():
        assert run(*REPORT)[0] == 0
        return Path("reports/R1-report.md").read_text()

    return write


def write_key(change, *severities):
    issues = [
        KEY["issues"][0] | {"id": f"{change}-{n}", "severity": severity} for n, severity in enumerate(severities, 1)
    ]
    Path(f"keys/{change}.json").write_text(json.dumps(KEY | {"change_id": change, "issues": issues}))


def write_run(
    number, *pairs, comments=({},), groups=(),
    change="C01", reviewer="R1", model="fake-1", finished=True, practice=False,
):
    """Writes a review and its saved files, with one pair for each question and one group for each comment."""
    key, review = Path(f"keys/{change}.json"), Path(f"reviews/{change}-{reviewer}-run{number}.json")
    review.write_text(json.dumps(REVIEW | {
        "change_id": change, "reviewer": reviewer, "run": number, "finished": finished,
        "comments": [REVIEW["comments"][0] | {"id": f"c{n}"} | fields for n, fields in enumerate(comments, 1)],
    }))
    for run in finished_runs({key: json.loads(key.read_text())}, {review: json.loads(review.read_text())}):
        answers = new_answers(run, SimpleNamespace(model=model, settings={})) | {"answered_by": model}
        labels = new_labels(run) | {"practice": practice}
        for question, label, (given, person) in zip(answers["questions"], labels["questions"], pairs):
            question["answers"], label["label"] = given, person
        for comment, group in zip(labels["comments"], groups):
            comment["label"] = group
        if any(given for given, _ in pairs):
            save(Path(f"answers/{run['name']}-answers.json"), answers)
        if groups or any(person for _, person in pairs):
            save(Path(f"labels/{run['name']}-labels.json"), labels)


def test_example(run):
    copytree(EXAMPLE, ".", dirs_exist_ok=True)
    run("grade", *FOLDERS[:6], "--fake", "fake/answers.json", "--yes")
    assert run(*REPORT) == (0, ["R1, final. The report is in reports/R1-report.md"])
    for name in "R1-report.md", "R1-report.json":
        assert Path("reports", name).read_text() == Path("report", name).read_text()


@pytest.mark.parametrize("pairs, status, score", [
    ([CAUGHT, CAUGHT, CLOSE], "final", "**Caught 1 of 1 known issues** (95% range 21% to 100%)"),
    ([CAUGHT, MISSED, CLOSE], "final", "**Caught 0 of 1 known issues** (95% range 0% to 79%)"),
    ([CAUGHT, CAUGHT, LEFT_OPEN], "draft", "**Caught 0, not caught 0, still open 1, of 1 known issues**"),
    ([CAUGHT, CAUGHT], "draft", "**Caught 0, not caught 0, still open 1, of 1 known issues**"),
])
def test_score(report, pairs, status, score):
    for number, pair in enumerate(pairs, 1):
        write_run(number, pair)
    markdown = report()
    assert markdown.startswith(f"# R1, {status}\n")
    assert f"\n{score}\n\nUnlisted comments: " in markdown
    assert ("95% range" in markdown) == (status == "final")


def test_severity(report):
    write_key("C01", *["high"] * 5, *["medium"] * 6, *["low"] * 4)
    pairs = [CAUGHT] * 4 + [MISSED] + [CAUGHT] * 3 + [CLOSE] * 3 + [CAUGHT] + [MISSED] * 3
    for number in 1, 2, 3:
        write_run(number, *pairs)
    markdown = report()
    assert "**Caught 8 of 15 known issues** (95% range 30% to 75%)" in markdown
    assert "| high | 4 | 1 | 0 | 5 |\n| medium | 3 | 3 | 0 | 6 |\n| low | 1 | 3 | 0 | 4 |\n" in markdown


@pytest.mark.parametrize("pairs, result, caught", [
    ([CAUGHT, MISSED], "caught by c1", 1),
    ([NO_REASON, CAUGHT], "caught by c1, c2", 1),
    ([NO_REASON, CLOSE], "caught by c1 (didn't say why)", 1),
    ([LEFT_OPEN, NO_REASON], "caught by c2 (didn't say why, not on the listed lines)", 1),
    ([LEFT_OPEN, CLOSE], "needs a person for c1", 0),
    ([LEFT_OPEN, LEFT_OPEN], "needs a person for c1, c2", 0),
    ([CLOSE, WRONG_CAUSE], "close, c1 (vague), c2 (wrong cause)", 0),
    ([MISSED, CLOSE], "close, c2 (vague)", 0),
    ([MISSED, MISSED], "missed", 0),
])
def test_result_of_a_run(report, pairs, result, caught):
    write_run(1, *pairs, comments=[{}, {"start_line": 1, "end_line": 1}])
    assert f"| C01-1 | high | {result} | not enough runs | {caught} of 1 runs |" in report()


def test_runs_that_dont_count(report):
    write_key("C02", "low")
    write_key("C03")
    for number in 1, 2, 4:
        write_run(number, CAUGHT)
    write_run(3, finished=False)
    markdown = report()
    assert markdown.startswith("# R1, draft\n")
    assert "\nUnlisted comments: 0 in 3 finished runs, 0.0 per run. " in markdown
    assert """
| Issue | Severity | Run 1 | Run 2 | Run 3 | Run 4 | Overall | Caught in |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C01-1 | high | caught by c1 | caught by c1 | not finished | caught by c1 | caught | 3 of 3 runs |
| C02-1 | low | no review | no review | no review | no review | not enough runs | 0 of 0 runs |
""" in markdown
    assert markdown.endswith("\n## Runs that didn't finish\n\n- C01-R1-run3\n\nChanges without a review: C02, C03\n")


def test_every_issue_is_explained_once(report):
    write_key("C01", "high", "low", "medium")
    write_key("C02", "low")
    for number in 1, 2, 3:
        write_run(number, CAUGHT, MISSED, LEFT_OPEN)
    markdown = report()
    assert f"""\
| 0 of 0 runs |

- C01-1: {PROBLEM}
- C01-3: {PROBLEM}
- C02-1: {PROBLEM}

## Close and missed issues

### C01-2, low severity

- Problem: {PROBLEM}
""" in markdown
    assert markdown.count(PROBLEM) == 4


def test_review_without_comments(report):
    write_run(1, CAUGHT)
    write_run(2, comments=[])
    write_run(3, comments=[])
    markdown = report()
    assert markdown.startswith("# R1, final\n")
    assert """\
| C01-1 | high | caught by c1 | missed | missed | not caught | 1 of 3 runs |

## Close and missed issues
""" in markdown


def test_only_reviews_without_comments(report):
    for number in 1, 2, 3:
        write_run(number, comments=[])
    markdown = report()
    assert markdown.startswith("""\
# R1, final

## Judge

- Judge: none
- Answers: 0 from the judge, 0 from a person, 0 still open

## Score

**Caught 0 of 1 known issues** (95% range 0% to 79%)
""")
    assert "\nNo comment came close.\n" in markdown


def test_no_known_issues(report):
    write_key("C01")
    write_run(1)
    markdown = report()
    assert markdown.startswith("# R1, final\n")
    assert "\nThere are no known issues, so there's no score.\n\nUnlisted comments: 1 in 1 finished runs" in markdown
    assert "%" not in markdown
    assert "\n## Known issues\n\nNone\n\n## Close and missed issues\n\nNone\n" in markdown
    assert markdown.endswith("\n## Runs that didn't finish\n\nNone\n")


def test_only_unfinished_runs(report):
    write_run(1, finished=False)
    markdown = report()
    assert "\nUnlisted comments: 0 in 0 finished runs, 0 per run. " in markdown
    assert "| C01-1 | high | not finished | not enough runs | 0 of 0 runs |" in markdown


def test_close_and_missed(report):
    write_key("C01", "high", "low", "medium")
    # Only the first issue was caught in most of the runs.
    write_run(1, CAUGHT, CLOSE, MISSED, comments=[{"text": "One"}])
    write_run(2, CAUGHT, CAUGHT, MISSED, comments=[{"text": "Two"}])
    write_run(3, CLOSE, WRONG_CAUSE, MISSED, comments=[{"text": "Three"}])
    explained = f"""
- Problem: {PROBLEM}
- Result: A 100 euro order gets 2 euros of tax instead of 20.
"""
    assert f"""
## Close and missed issues

### C01-2, low severity
{explained}
C01-R1-run1 c1 (vague): shop/tax.py, after the change, line 20

```text
One
```

C01-R1-run3 c1 (wrong cause): shop/tax.py, after the change, line 20

```text
Three
```

### C01-3, medium severity
{explained}
No comment came close.

## Unlisted comments
""" in report()


def test_unlisted(report):
    comments = [{"text": text} for text in ("One", "Two", "Three", "Four", "Five", "Six", "Seven")]
    # The last one was sorted before its question was answered.
    groups = ["false", "real", "other", "other", "other", "false", "false"]
    write_run(1, *[MISSED] * 6, CAUGHT, comments=comments, groups=groups)
    write_run(2, MISSED)
    markdown = report()
    assert "\nUnlisted comments: 7 in 2 finished runs, 3.5 per run. Sorted as false: 2, not sorted yet: 1." in markdown
    assert """
## Unlisted comments

| Run | Unlisted | Real | False | Other | Not sorted yet |
| --- | --- | --- | --- | --- | --- |
| C01-R1-run1 | 6 | 1 | 2 | 3 | 0 |
| C01-R1-run2 | 1 | 0 | 0 | 0 | 1 |

### Sorted as real

C01-R1-run1 c2: shop/tax.py, after the change, line 20

```text
Two
```

### Sorted as false

C01-R1-run1 c1: shop/tax.py, after the change, line 20

```text
One
```

C01-R1-run1 c6: shop/tax.py, after the change, line 20

```text
Six
```

## Runs that didn't finish
""" in markdown


@pytest.mark.parametrize("text, fence, shown", [
    ("# R2, final\n\n| a | b |\n| --- | --- |\n![x](y.png) [z](w)", "```", None),
    ("<details><summary>More</summary>\n\n<!-- hidden", "```", None),
    ("    indented\n\n\ttab \n\n", "```", None),
    ("~~~\nnever closed", "```", None),
    ("```python\nnever closed", "````", None),
    ("a ````` b\n```\nc\n```", "``````", None),
    ("a\r\nb\rc\r", "```", "a\nb\nc\n"),
    ("\x1b[2Ja\x00\x9b", "```", "\ufffd[2Ja\ufffd\ufffd"),
    ("``\x08`", "```", "``\ufffd`"),
    ("a\ud83d", "```", "a\ufffd"),
])
def test_comment_as_plain_text(report, text, fence, shown):
    write_run(1, MISSED, comments=[{"text": "Text"}], groups=["real"])
    expected = report().replace("```text\nText\n```", f"{fence}text\n{shown or text}\n{fence}")
    write_run(1, MISSED, comments=[{"text": text}], groups=["real"])
    assert report() == expected
    summary = json.loads(Path("reports/R1-report.json").read_text())
    assert summary["sorted_comments"]["real"][0]["comment"]["text"] == text


@pytest.mark.parametrize("fields, where", [
    ({"version": "before"}, "shop/tax.py, before the change, line 20"),
    ({"end_line": 201}, "shop/tax.py, after the change, lines 20 to 201"),
    ({"kind": "file"} | NO_LINES, "shop/tax.py, the whole file"),
    ({"kind": "general", "file": None} | NO_LINES, "not on any line"),
])
def test_where_a_comment_sits(report, fields, where):
    write_run(1, MISSED, comments=[fields], groups=["real"])
    assert f"\nC01-R1-run1 c1: {where}\n" in report()


@pytest.mark.parametrize("text, shown", [
    ("see https://example.com/tax_rate?a=1&b=2|c", "see <https://example.com/tax_rate?a=1&b=2|c>"),
    ("https://example.com/x<details>", r"<https://example.com/x>\<details>"),
    ("HTTPS://example.com/a>b ftp://example.com/a`b`", r"<HTTPS://example.com/a>>b <ftp://example.com/a>\`b\`"),
    ("(http://example.com) (http://example.com/b_(cd))", "(<http://example.com>) (<http://example.com/b_(cd)>)"),
    ('"http://example.com/a" “http://example.com/b”', '"<http://example.com/a>" “<http://example.com/b>”'),
    ("‘http://example.com/a’ „http://example.com/b“", "‘<http://example.com/a>’ „<http://example.com/b>“"),
    ("http://example.com/a.,:;!?'*_~]", r"<http://example.com/a>.,:;!?'\*\_\~]"),
    ("wwwa www.example.com/a_b<details>", r"wwwa www\.example.com/a\_b\<details>"),
    ("https://<b>", r"https://\<b>"),
])
def test_links(report, text, shown):
    issue = KEY["issues"][0] | {"id": "https://example.com/a|b_c", "problem": text}
    Path("keys/C01.json").write_text(json.dumps(KEY | {"issues": [issue]}))
    write_run(1, CAUGHT)
    markdown = report()
    assert "\n| <https://example.com/a\\|b_c> | high | caught by c1 |" in markdown
    assert f"\n- <https://example.com/a|b_c>: {shown}\n" in markdown


def test_signs_in_other_texts(report):
    write_run(1, MISSED, comments=[{"file": "a/__init__\\<b>|[x]`$1`&*~\n\x1b.py"}], groups=["real"])
    expected = r"a/\_\_init\_\_\\\<b>|\[x]\`\$1\`\&\*\~ " + "\ufffd.py, after the change, line 20"
    assert f"\nC01-R1-run1 c1: {expected}\n" in report()


@pytest.mark.parametrize("caught, missed, fields, numbers", [
    (10, 20, {}, None),
    (10, 19, {}, (29, 10, 19, 29)),
    (9, 21, {}, (30, 9, 21, 30)),
    (21, 9, {}, (30, 21, 9, 30)),
    (10, 20, {"practice": True}, (0, 0, 0, 0)),
    (10, 20, {"reviewer": "R2"}, None),
    (9, 20, {"reviewer": "R2"}, (29, 9, 20, 0)),
    (10, 20, {"reviewer": "R2", "model": "fake-2"}, (0, 0, 0, 0)),
])
def test_judge_not_checked_enough(report, caught, missed, fields, numbers):
    write_key("C02", *["low"] * (caught + missed))
    write_run(1, CAUGHT)
    # It goes by the labels, even if the judge is always wrong.
    write_run(1, *[([NO] * 3, YES)] * caught, *[([YES] * 3, NO)] * missed, change="C02", **fields)
    line = "## Judge"
    if numbers:
        results, yes, no, own = numbers
        line = (
            f"**Judge not checked enough:** {results} labelled results (30 needed), {yes} caught and {no} close or "
            f"missed (10 needed of each). {own} of the results are for R1."
        )
    assert report().splitlines()[2] == line


@pytest.mark.parametrize("pair", [BOTH_YES, ([], YES), ([YES, NO, YES], YES)])
def test_person_gave_every_answer(report, pair):
    for number in 1, 2, 3:
        write_run(number, pair)
    markdown = report()
    assert markdown.startswith("# R1, final\n\n## Judge\n")
    assert "\n- Answers: 0 from the judge, 3 from a person, 0 still open\n" in markdown


def test_same_number_as_compare(run, report):
    pairs = [BOTH_YES, BOTH_NO, ([YES] * 3, NO), ([YES, NO, YES], YES), LEFT_OPEN, CAUGHT]
    write_run(1, *pairs, comments=[{}] * 6)
    write_run(2, ([NO] * 3, YES), practice=True)
    write_run(3, comments=[])
    write_run(1, BOTH_NO, reviewer="R2")
    markdown = report()
    assert "\n- Answers: 1 from the judge, 5 from a person, 1 still open\n" in markdown
    assert "\n- The judge matched a person in 3 of 4 answers, for all reviewers " in markdown
    assert "Answers: 3 of 4 match, kappa 0.50" in run("compare", *FOLDERS)[1]


@pytest.mark.parametrize("versions, shown", [
    (["2.1.358", "2.1.358", "2.1.358"], []),
    (["2.1.358", "2.1.360", "2.1.358"], ["- The answers are from several versions of claude: 2.1.358, 2.1.360"]),
    (["2.1.358", None, None], ["- The answers are from several versions of claude: 2.1.358, unknown"]),
])
def test_claude_versions(report, versions, shown):
    write_run(1, ([YES | {"claude_version": version} for version in versions], None))
    assert [line for line in report().splitlines() if "versions" in line] == shown


def test_problem_in_a_file(run):
    write_run(1, CAUGHT)
    Path("keys/C01.json").write_text(json.dumps(KEY | {"stars": 5}))
    assert run(*REPORT) == (1, ["keys/C01.json, stars: is not a known field"])


def test_two_judges(run):
    write_run(1, CAUGHT)
    write_run(2, ONLY_TWO, model="fake-2")
    assert run(*REPORT) == (1, [
        f"answers/C01-R1-run2-answers.json: another judge than in {ANSWERS1}, model fake-2 instead of fake-1",
        "Questions without an answer from the judge or a person: 1 (1 in C01-R1-run2)",
    ])
    assert not any(Path("reports").iterdir())


def test_judge_without_a_name(report):
    # The files of R0 come first, but its judge has another date.
    write_run(1, CAUGHT, reviewer="R0", model=OLD)
    write_run(1, CAUGHT)
    save(ANSWERS1, json.loads(ANSWERS1.read_text()) | {"answered_by": None})
    write_run(2, CAUGHT, model=NEW)
    assert f"\n- Judge: {NEW}, instructions version {VERSION}\n" in report()


def test_missing_answers(run):
    write_run(1, ONLY_TWO, CAUGHT, ONLY_TWO, comments=[{}] * 3)
    write_run(2)
    write_run(3, ([], YES))
    write_run(1, ONLY_TWO, reviewer="R2")
    assert run(*REPORT) == (1, [
        "Questions without an answer from the judge or a person: 3 (2 in C01-R1-run1, 1 in C01-R1-run2)",
    ])
    assert not any(Path("reports").iterdir())


@pytest.mark.parametrize("path, part", [
    ("keys/C01.json", "the answer key"),
    ("reviews/C01-R1-run1.json", "the review"),
])
def test_something_changed(run, path, part):
    write_run(1, BOTH_YES)
    Path(path).write_text(Path(path).read_text() + "\n")
    assert run(*REPORT) == (1, [
        f"{ANSWERS1}: {part} has changed since the first answers were saved",
        f"labels/C01-R1-run1-labels.json: {part} has changed since the first labels were saved",
    ])
    assert not any(Path("reports").iterdir())


def test_unknown_reviewer(run):
    write_run(1, CAUGHT, reviewer="R2")
    with pytest.raises(SystemExit) as error:
        run(*REPORT)
    assert str(error.value) == "There's no review from R1 in reviews"
