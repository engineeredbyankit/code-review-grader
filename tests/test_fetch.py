import json
import shutil
from http.client import IncompleteRead
from pathlib import Path

import pytest

from grader.__main__ import main

EXAMPLE = Path(__file__).parent.parent / "example"
KEY = Path("keys/C01.json")
HEAD = "2" * 40
OTHER_COMMIT = "3" * 40
LINK = "https://github.com/example/shop/pull/12"
REVIEW = Path("reviews/C01-R1-run1.json")
RAW = Path("raw/C01-R1-run1-github.json")
TOKEN = "made-up-Q7vX2mLr9TzW4kBn"
HINT = (
    "A private project needs a token in GRADER_GITHUB_TOKEN that can read its pull requests, "
    "and so do more than 60 requests an hour"
)
NO_LINES = {"version": None, "start_line": None, "end_line": None}


class GitHub:
    """Stands in for the connection to GitHub, and sends its lists in pages of 100, like the real one."""

    def __init__(self):
        self.commits = [{"sha": "1" * 40}, {"sha": HEAD}, {"sha": OTHER_COMMIT}]
        self.reviews, self.comments, self.conversation = [], [], []
        self.calls = []
        self.error = None

    def review(self, body="", account="robin", **fields):
        n = len(self.reviews) + 1
        self.reviews.append({
            "id": n,
            "user": {"login": account},
            "body": body,
            "commit_id": HEAD,
            "submitted_at": "2026-12-25T10:00:00Z",
            "html_url": f"{LINK}#pullrequestreview-{n}",
        } | fields)
        return n

    def comment(self, body="Wrong rate", account="robin", review=None, line=20, **fields):
        """Adds a comment on one line, with its own review if there's none yet."""
        n = len(self.comments) + 1
        self.comments.append({
            "id": n,
            "pull_request_review_id": review or self.review(account=account),
            "user": {"login": account},
            "body": body,
            "path": "shop/tax.py",
            "subject_type": "line",
            # After another push, line and commit_id are different, but the original ones stay.
            "commit_id": OTHER_COMMIT,
            "original_commit_id": HEAD,
            "line": None,
            "original_line": line,
            "original_start_line": None,
            "side": "RIGHT",
            "start_side": None,
            "created_at": "2026-12-25T09:00:00Z",
            "html_url": f"{LINK}#discussion_r{n}",
        } | fields)

    def talk(self, body, account="robin", **fields):
        n = len(self.conversation) + 1
        self.conversation.append({
            "id": n,
            "user": {"login": account},
            "body": body,
            "created_at": "2026-12-25T11:00:00Z",
            "html_url": f"{LINK}#issuecomment-{n}",
        } | fields)

    def __call__(self, host, timeout):
        assert host == "api.github.com"
        return self

    def request(self, method, path, headers):
        self.calls.append((method, path, headers))

    def getresponse(self):
        if isinstance(self.error, Exception):
            raise self.error
        self.status, self.link, content = 200, "", None
        if self.error:
            self.status, content = self.error
        else:
            path, options = self.calls[-1][1].split("?per_page=100")
            page = int(options.removeprefix("&page=") or 1)
            items = {
                "/repos/example/shop/pulls/12/commits": self.commits,
                "/repos/example/shop/pulls/12/reviews": self.reviews,
                "/repos/example/shop/pulls/12/comments": self.comments,
                "/repos/example/shop/issues/12/comments": self.conversation,
            }[path]
            content = items[page * 100 - 100:page * 100]
            if len(items) > page * 100:
                address = f"https://api.github.com{path}?per_page=100&page="
                self.link = f'<{address}{page + 1}>; rel="next", <{address}9>; rel="last"'
        self.content = json.dumps(content).encode()
        return self

    def read(self):
        return self.content

    def getheader(self, name, default):
        return {"Link": self.link}[name] or default

    def close(self):
        pass


@pytest.fixture
def github(monkeypatch):
    github = GitHub()
    monkeypatch.setattr("grader.fetch.HTTPSConnection", github)
    return github


@pytest.fixture
def fetch(github, tmp_path, monkeypatch, capsys):
    """Runs fetch with the example's answer key, and returns the exit code and the printed lines."""
    monkeypatch.chdir(tmp_path)
    shutil.copytree(EXAMPLE / "keys", "keys")
    Path("reviews").mkdir()
    Path("raw").mkdir()
    monkeypatch.delenv("GRADER_GITHUB_TOKEN", raising=False)
    options = {
        "--keys": "keys", "--reviews": "reviews", "--raw": "raw", "--change": "C01", "--link": LINK,
        "--account": "robin", "--reviewer": "R1", "--run": "1", "--finished": "yes",
    }

    def run(*more, **changed):
        words = options | {f"--{name}": value for name, value in changed.items()}
        pairs = [pair for pair in words.items() if pair[1] is not None]
        monkeypatch.setattr("sys.argv", ["grader", "fetch", *sum(pairs, ()), *more])
        try:
            code = main()
        except SystemExit as stop:
            code = stop.code
        if isinstance(code, str):
            # Python prints the text and ends with 1.
            return 1, code.splitlines()
        printed = capsys.readouterr()
        return code, (printed.out + printed.err).splitlines()

    return run


def load(path):
    return json.loads(path.read_text())


def comments():
    return load(REVIEW)["comments"]


def texts():
    return [comment["text"] for comment in comments()]


def files():
    return [str(path) for folder in ("reviews", "raw") for path in sorted(Path(folder).iterdir())]


def test_review_file(fetch, github):
    github.comment("This is 2%, not 20%.")
    assert fetch()[0] == 0
    assert load(REVIEW) == {
        "spec_version": "1.0",
        "change_id": "C01",
        "reviewer": "R1",
        "run": 1,
        "finished": True,
        "comments": [{
            "id": "c1", "kind": "line", "file": "shop/tax.py", "version": "after", "start_line": 20, "end_line": 20,
            "text": "This is 2%, not 20%.",
        }],
    }
    assert load(RAW) == {
        "pull_request": LINK,
        "commits": github.commits,
        "reviews": github.reviews,
        "comments": github.comments,
        "conversation": github.conversation,
    }


@pytest.mark.parametrize("fields, expected", [
    ({"line": 20}, ("line", "after", 20, 20)),
    # A few comments on one line have a side for the start, but no line.
    ({"line": 1, "start_side": "RIGHT"}, ("line", "after", 1, 1)),
    ({"line": 21, "original_start_line": 18, "start_side": "RIGHT"}, ("line", "after", 18, 21)),
    ({"line": 8, "side": "LEFT"}, ("line", "before", 8, 8)),
    ({"line": 8, "side": "LEFT", "original_start_line": 6, "start_side": "LEFT"}, ("line", "before", 6, 8)),
    # From a deleted line to a new one
    ({"line": 12, "original_start_line": 30, "start_side": "LEFT"}, ("line", "after", 12, 12)),
    # GitHub says line 1 for a whole file.
    ({"line": 1, "subject_type": "file"}, ("file", None, None, None)),
])
def test_place(fetch, github, fields, expected):
    github.comment(**fields)
    fetch()
    [comment] = comments()
    assert (comment["kind"], comment["version"], comment["start_line"], comment["end_line"]) == expected
    assert comment["file"] == "shop/tax.py"


def test_general_comments(fetch, github):
    github.review("The rate is wrong.")
    github.review("")
    github.talk("I looked at everything.")
    fetch()
    general = {"kind": "general", "file": None} | NO_LINES
    assert comments() == [
        {"id": "c1", "text": "The rate is wrong."} | general, {"id": "c2", "text": "I looked at everything."} | general,
    ]


def test_only_a_comment_in_the_conversation(fetch, github):
    github.talk("The rate is wrong.")
    fetch()
    assert texts() == ["The rate is wrong."]


def test_order(fetch, github):
    # The comments on lines were written before the review, but only posted together with it.
    second = github.review("review 2", submitted_at="2026-12-25T12:00:00Z")
    first = github.review("review 1", submitted_at="2026-12-25T10:00:00Z")
    github.comment("line 1 of 2", review=second, created_at="2026-12-25T08:00:00Z")
    github.comment("line 2 of 2", review=second, created_at="2026-12-25T09:00:00Z")
    github.comment("line of 1", review=first, created_at="2026-12-25T07:00:00Z")
    github.talk("talk 1", created_at="2026-12-25T09:30:00Z")
    github.talk("talk 2", created_at="2026-12-25T11:00:00Z")
    fetch()
    assert texts() == ["talk 1", "review 1", "line of 1", "talk 2", "review 2", "line 1 of 2", "line 2 of 2"]
    assert [comment["id"] for comment in comments()] == ["c1", "c2", "c3", "c4", "c5", "c6", "c7"]


def test_replies_and_other_accounts(fetch, github):
    github.comment("mine")
    github.comment("my reply", in_reply_to_id=1)
    github.comment("not mine", account="anna")
    github.comment("anna's reply", account="anna", review=1, in_reply_to_id=1)
    github.review("not mine", account="anna")
    github.comment("not mine", account="Table", review=github.review("not mine", account="table[bot]"))
    _, lines = fetch()
    assert texts() == ["mine"]
    assert lines[2:4] == ["Accounts: robin", "Other accounts, left out: anna (2), table[bot] (1), Table (1)"]
    # The file with everything from GitHub has them all.
    assert load(RAW)["comments"] == github.comments


@pytest.mark.parametrize("body, text", [
    ("<!-- id: 1 -->\r\nWrong rate\r\n<!-- a\n\nb -->", "Wrong rate"),
    ("- [ ] <!-- box --> Try again", "- [ ]  Try again"),
    ("<details>\n<summary>More</summary>\n\n2%\n</details>", "<details>\n<summary>More</summary>\n\n2%\n</details>"),
    ("```html\n<!-- shown -->\n\n<b>\n```\n<!-- gone -->", "```html\n<!-- shown -->\n\n<b>\n```"),
    ("~~~\n<!-- shown -->\n~~~", "~~~\n<!-- shown -->\n~~~"),
    ("Put `<!-- shown -->` here<!-- gone --> or ``a ` <!-- b -->``", "Put `<!-- shown -->` here or ``a ` <!-- b -->``"),
    ("````md\n```\n<!-- shown -->\n```\n````", "````md\n```\n<!-- shown -->\n```\n````"),
    ("<!-- use `x`:\n```\ncode\n```\n-->Wrong `rate`<!-- ` -->", "Wrong `rate`"),
    ("Comments start with <!-- in HTML", "Comments start with <!-- in HTML"),
])
def test_hidden_comments(fetch, github, body, text):
    github.comment(body)
    fetch()
    assert texts() == [text]


@pytest.mark.parametrize("body", ["", None, " \r\n", "<!-- nothing to see -->", "\u200b"])
def test_nothing_to_see(fetch, github, body):
    github.review(body)
    github.talk("Something")
    fetch()
    assert texts() == ["Something"]


def test_every_page(fetch, github):
    github.commits = [{"sha": f"{n:040}"} for n in range(249)] + [{"sha": HEAD}]
    review = github.review()
    for n in range(150):
        github.comment(f"comment {n}", review=review)
        github.review(f"review {n}")
        github.talk(f"talk {n}")
    assert fetch()[1][0] == f"Comments saved in {REVIEW}: 450"
    assert len(set(texts())) == 450
    assert len(github.calls) == 3 + 2 * 3


@pytest.mark.parametrize("account", ["table[bot]", "Table", "TABLE[BOT]", "table"])
def test_two_accounts(fetch, github, account):
    review = github.review("Review by table[bot].", account="table[bot]")
    github.comment("Table is on a line.", account="Table", review=review)
    github.review("A second review", account="table[bot]", submitted_at="2026-12-25T10:30:00Z")
    github.talk("Ask @table.", account="table[bot]")
    github.comment("Something else", account="anna")
    code, lines = fetch(account=account)
    assert texts() == ["Review by R1.", "R1 is on a line.", "A second review", "Ask R1."]
    assert (code, lines) == (0, [
        f"Comments saved in {REVIEW}: 4",
        "First comment: 2026-12-25 10:00, last comment: 2026-12-25 11:00 (UTC)",
        "Accounts: Table, table[bot]",
        "Other accounts, left out: anna (1)",
        "Replaced with R1: Table (1), @table (1), table[bot] (1)",
        "Still in the texts, maybe as a normal word or inside a longer one: table (0)",
    ])


@pytest.mark.parametrize("account, names, text, expected", [
    ("robin", [], "Robin and ROBIN, @robin or robin's", "R1 and R1, R1 or R1's"),
    ("robin", [], "robins, robinbot and robin2", "robins, robinbot and robin2"),
    ("robin", [], "_robin_, _by @robin_ and robin_images/robin.png", "_R1_, _by R1_ and R1_images/R1.png"),
    ("robin", [], "?text=Thanks%20robin%20and%20%40Robin", "?text=Thanks%20R1%20and%20%40R1"),
    ("RobinA", [], "RobinA, @robina, robina", "R1, R1, robina"),
    ("table[bot]", [], "table[bot], @table[bot], @table, @Table and TABLE[BOT]", "R1, @R1, R1, R1 and R1"),
    ("table[bot]", [], "The table, Table and tables. table@table.com", "The table, Table and tables. table@table.com"),
    ("table[bot]", ["Table"], "Table locks the table", "R1 locks the table"),
    ("table[bot]", ["table"], "Table locks the table", "R1 locks the R1"),
    ("robin", ["al", "Al Smith"], "AL SMITH, Al Smith and al, also `al`", "R1 SMITH, R1 and R1, also `R1`"),
    ("robin", ["robinbot", "R. (B)"], "robinbot, Robin and R. (B)", "R1, R1 and R1"),
])
def test_names(fetch, github, account, names, text, expected):
    github.review(text, account=account)
    fetch(*(["--names", *names] if names else []), account=account)
    assert texts() == [expected]


@pytest.mark.parametrize("code_name", [r"R\1", r"R\new", "R\\"])
def test_code_name_with_a_backslash(fetch, github, code_name):
    github.review("Review by robin.")
    assert fetch(reviewer=code_name)[0] == 0
    [path] = Path("reviews").iterdir()
    assert load(path)["comments"][0]["text"] == f"Review by {code_name}."


def test_count_of_names(fetch, github):
    github.review("Table[bot] and @table, the table, tables <!-- @table -->", account="table[bot]")
    github.talk("@Table found it with Eve. EVE's TABLE", account="table[bot]")
    _, lines = fetch("--names", "Eve", "al", account="table[bot]")
    assert lines[-2:] == [
        "Replaced with R1: table[bot] (1), @table (2), Eve (1), al (0)",
        "Still in the texts, maybe as a normal word or inside a longer one: table (3), eve (1), al (0)",
    ]


def test_wrong_account_name(fetch, github):
    github.comment(account="robin")
    github.comment(account="robin")
    github.comment("Only a reply", account="eve", in_reply_to_id=1)
    github.review("", account="max")
    github.talk("Hello", account="table[bot]")
    assert fetch(account="robn") == (1, [
        "There are no comments from robn. Accounts that wrote some: robin (2), table[bot] (1)",
        "If the review really found nothing, add --found-nothing",
    ])
    assert fetch(account="max")[1][0].startswith("There are no comments from max.")
    assert files() == []


def test_found_nothing(fetch):
    assert fetch("--found-nothing") == (0, [
        f"Comments saved in {REVIEW}: 0",
        "Accounts: none",
        "Other accounts, left out: none",
        "Replaced with R1: none",
        "Still in the texts, maybe as a normal word or inside a longer one: none",
    ])
    assert (load(REVIEW)["finished"], comments()) == (True, [])


def test_found_nothing_is_wrong(fetch, github):
    github.comment()
    assert fetch("--found-nothing") == (1, ["--found-nothing can't be right. Comments from robin: 1"])
    assert files() == []


@pytest.mark.parametrize("count", [0, 2])
def test_not_finished(fetch, github, count):
    for _ in range(count):
        github.comment()
    assert fetch(finished="no")[0] == 0
    assert (load(REVIEW)["finished"], len(comments())) == (False, count)


@pytest.mark.parametrize("kind, fields, link", [
    ("comment", {"original_commit_id": OTHER_COMMIT}, f"{LINK}#discussion_r2 on {OTHER_COMMIT}"),
    ("review", {"commit_id": OTHER_COMMIT}, f"{LINK}#pullrequestreview-2 on {OTHER_COMMIT}"),
    ("review", {"commit_id": None}, f"{LINK}#pullrequestreview-2 on a deleted commit"),
])
def test_another_commit(fetch, github, kind, fields, link):
    github.comment()
    getattr(github, kind)("Too late", **fields)
    assert fetch() == (1, [f"Comments on another commit than {HEAD}: 1 of 2, such as {link}"])
    assert files() == []


def test_another_commit_that_does_not_matter(fetch, github):
    github.comment()
    github.comment("A reply", in_reply_to_id=1, original_commit_id=OTHER_COMMIT)
    github.comment(account="anna", original_commit_id=OTHER_COMMIT)
    github.review("", commit_id=OTHER_COMMIT)
    assert fetch()[0] == 0


def test_wrong_link(fetch, github):
    github.commits = [{"sha": OTHER_COMMIT}]
    github.talk("Only a comment in the conversation")
    code, lines = fetch()
    assert (code, lines[0]) == (1, f"{HEAD} isn't a commit in this pull request")
    assert len(github.calls) == 1
    assert files() == []


def test_review_that_is_not_submitted(fetch, github):
    github.review("Not ready yet", account="anna")
    del github.reviews[0]["submitted_at"]
    github.comment()
    _, lines = fetch(account="anna")
    assert lines[0] == "There are no comments from anna. Accounts that wrote some: robin (1)"


def test_deleted_account(fetch, github):
    github.review("Who am I?", user=None)
    github.comment()
    assert fetch()[1][3] == "Other accounts, left out: ghost (1)"


def test_very_old_comment(fetch, github):
    github.comment(line=None)
    github.comments[0]["pull_request_review_id"] = None
    github.talk("Something newer")
    code, lines = fetch()
    assert (code, lines[0]) == (1, f"{REVIEW}, comment 1, start_line: must be a whole number, 1 or higher")
    assert files() == []


@pytest.mark.parametrize("there, content", [
    ("reviews/C01-R1-run1.json", "C01-R1-run1.json"),
    ("reviews/other-name.json", "C01-R1-run1.json"),
    ("reviews/C01-R1-run1.json", "C01-R1-run2.json"),
    ("raw/C01-R1-run1-github.json", "C01-R1-run1.json"),
])
def test_already_there(fetch, github, there, content):
    shutil.copy(EXAMPLE / "reviews" / content, there)
    before = Path(there).read_text()
    assert fetch() == (1, [f"{there} is already there, and fetch never overwrites a file"])
    assert (files(), Path(there).read_text(), github.calls) == ([there], before, [])


@pytest.mark.parametrize("changed", [
    {"run": "2"}, {"reviewer": "R2"}, {"run": "2", "link": "https://github.com/Example/SHOP/pull/12/files#diff-1"},
])
def test_same_pull_request_twice(fetch, github, changed):
    github.comment()
    fetch()
    calls = len(github.calls)
    assert fetch(**changed) == (1, [f"{RAW} is from the same pull request, but every run needs its own"])
    assert (files(), len(github.calls)) == ([str(REVIEW), str(RAW)], calls)


def test_another_pull_request(fetch, github):
    Path("raw/C01-R1-run2-github.json").write_text(json.dumps({"pull_request": f"{LINK}3"}))
    github.comment()
    assert fetch()[0] == 0


@pytest.mark.parametrize("folder", ["reviews", "raw/../reviews", "keys"])
def test_raw_folder_with_other_files(fetch, github, folder):
    assert fetch(raw=folder) == (1, [
        "--raw needs a folder of its own, because the file that goes there has the real names in it",
    ])
    assert github.calls == []


def test_no_answer_key(fetch, github):
    assert fetch(change="C02") == (1, ["There's no answer key for C02 in keys"])
    assert github.calls == []


def test_problems_in_a_file(fetch, github):
    KEY.write_text(json.dumps(load(KEY) | {"points": 5}))
    assert fetch() == (1, [f"{KEY}, points: is not a known field"])
    assert github.calls == []


@pytest.mark.parametrize("option, value, problem", [
    ("link", "https://github.com/example/shop/issues/12", f"must look like {LINK}"),
    ("link", "https://github.com/example/shop/pull/", f"must look like {LINK}"),
    ("link", "https://github.com/example/shop/pull/12x", f"must look like {LINK}"),
    ("link", "https://github.com.example.org/example/shop/pull/12", f"must look like {LINK}"),
    ("link", "http://github.com/example/shop/pull/12", f"must look like {LINK}"),
    ("run", "0", "must be a whole number, 1 or higher"),
    ("names", "", "must not be empty"),
])
def test_option_that_cannot_work(fetch, github, option, value, problem):
    code, lines = fetch(**{option: value})
    assert (code, lines[-1]) == (2, f"python -m grader fetch: error: argument --{option}: {problem}")
    assert github.calls == []


def test_finished_is_yes_or_no(fetch):
    assert fetch(finished="true")[0] == 2


@pytest.mark.parametrize("option", ["raw", "change", "link", "account", "reviewer", "run", "finished"])
def test_option_is_missing(fetch, option):
    code, lines = fetch(**{option: None})
    assert (code, lines[-1]) == (2, f"python -m grader fetch: error: the following arguments are required: --{option}")


@pytest.mark.parametrize("token, more", [("", {}), (f"{TOKEN}\r\n", {"Authorization": f"Bearer {TOKEN}"})])
def test_requests(fetch, github, monkeypatch, token, more):
    monkeypatch.setenv("GRADER_GITHUB_TOKEN", token)
    github.comment()
    _, lines = fetch()
    expected = {"Accept": "application/vnd.github+json", "User-Agent": "grader", "X-GitHub-Api-Version": "2026-03-10"}
    assert all((method, headers) == ("GET", expected | more) for method, _, headers in github.calls)
    assert TOKEN not in "".join(lines) + REVIEW.read_text() + RAW.read_text()


def test_token_that_cannot_work(fetch, github, monkeypatch):
    monkeypatch.setenv("GRADER_GITHUB_TOKEN", f"{TOKEN}\n{TOKEN}")
    assert fetch() == (1, ["GRADER_GITHUB_TOKEN has a space, a line break or another character that can't be in a key"])
    assert github.calls == []


@pytest.mark.parametrize("token, error, lines", [
    ("", (404, {"message": "Not Found"}), ['GitHub answered 404, {"message": "Not Found"}', HINT]),
    ("", (403, {"message": "Limit exceeded"}), ['GitHub answered 403, {"message": "Limit exceeded"}', HINT]),
    ("", (429, {"message": "Too many requests"}), ['GitHub answered 429, {"message": "Too many requests"}', HINT]),
    ("", (502, {"message": "Server Error"}), ['GitHub answered 502, {"message": "Server Error"}']),
    (TOKEN, (404, {"message": "Not Found"}), ['GitHub answered 404, {"message": "Not Found"}', HINT]),
    (TOKEN, (401, {"message": f"Wrong token {TOKEN}"}), ['GitHub answered 401, {"message": "Wrong token ***']),
    ("", (301, {"message": "Moved Permanently"}),
     ["The project has moved. Open the link in your browser, and use the address where you end up"]),
    ("", IncompleteRead(b"[{"), ["GitHub can't be reached: IncompleteRead(2 bytes read)"]),
    ("", TimeoutError("timed out"), ["GitHub can't be reached: timed out"]),
])
def test_error_from_github(fetch, github, monkeypatch, token, error, lines):
    monkeypatch.setenv("GRADER_GITHUB_TOKEN", token)
    github.error = error
    assert fetch() == (1, lines)
    assert len(github.calls) == 1
    assert files() == []
