import json
import re
import sys
from collections import Counter
from contextlib import closing
from http.client import HTTPException, HTTPSConnection

from grader.api_key import read_key, without_key
from grader.files import check_review, load_files, read_json, run_name
from grader.question import printable
from grader.saved import save

# How many seconds GitHub can take for one page.
TIME_LIMIT = 30

# Code goes from a run of backticks to the next one with the same length, in a line or as a block.
CODE = r"(?<!`)(`+|~~~+)(?!`).*?(?<!`)\1(?!`)"
HIDDEN = r"<!--.*?-->"

GENERAL = {"kind": "general", "file": None, "version": None, "start_line": None, "end_line": None}


def get(path, token):
    """Returns one page of a list, and the path of the next page or None."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "grader",
        "X-GitHub-Api-Version": "2026-03-10",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        # This never follows a redirect or uses a proxy, so nobody else gets the token.
        with closing(HTTPSConnection("api.github.com", timeout=TIME_LIMIT)) as connection:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            text = response.read().decode()
    except (OSError, HTTPException) as error:
        sys.exit(f"GitHub can't be reached: {without_key(str(error), token)}")
    if response.status == 301:
        sys.exit("The project has moved. Open the link in your browser, and use the address where you end up")
    if response.status != 200:
        problem = f"GitHub answered {response.status}, {without_key(text, token)}"
        if response.status in (403, 404, 429):
            problem += "\nA private project needs a token in GRADER_GITHUB_TOKEN that can read its pull requests, "
            problem += "and so do more than 60 requests an hour"
        sys.exit(problem)
    next_page = re.search(r'<https://api\.github\.com([^>]+)>; rel="next"', response.getheader("Link", ""))
    return json.loads(text), next_page[1] if next_page else None


def get_all(path, token):
    items = []
    path += "?per_page=100"
    while path:
        page, path = get(path, token)
        items += page
    return items


def login(item):
    # GitHub shows a deleted account as ghost.
    return item["user"]["login"] if item["user"] else "ghost"


def visible(text):
    """Takes out hidden comments, but not inside code, where a person can see them."""
    # Whichever starts first wins, because a hidden comment can have code in it too.
    parts = re.compile(f"{CODE}|{HIDDEN}", re.DOTALL)
    return parts.sub(lambda match: "" if match[0].startswith("<!--") else match[0], text).strip()


def place(comment):
    if comment["subject_type"] == "file":
        return GENERAL | {"kind": "file", "file": comment["path"]}
    # The fields without "original" move or go empty when someone pushes after the review.
    start, end = comment["original_start_line"], comment["original_line"]
    # From one side of the diff to the other, the two numbers belong to different versions of the file.
    if not start or comment["start_side"] != comment["side"]:
        start = end
    return {
        "kind": "line",
        "file": comment["path"],
        "version": "after" if comment["side"] == "RIGHT" else "before",
        "start_line": start,
        "end_line": end,
    }


def new_post(item, time, commit, where):
    return {
        "account": login(item),
        "time": time,
        "commit": commit,
        "link": item["html_url"],
        "comment": where | {"text": visible(item["body"] or "")},
    }


def find_posts(reviews, comments, conversation):
    """Returns everything that has something to see, in the order it was posted."""
    posts, submitted = [], {}
    for review in reviews:
        # One that isn't submitted yet has no date, and only its author can see it.
        if time := review.get("submitted_at"):
            submitted[review["id"]] = time
            posts.append(new_post(review, time, review["commit_id"] or "a deleted commit", GENERAL))
    for comment in comments:
        # Comments on lines are posted together with their review, even if they were written before.
        time = submitted.get(comment["pull_request_review_id"], comment["created_at"])
        posts.append(new_post(comment, time, comment["original_commit_id"], place(comment)))
    for comment in conversation:
        # GitHub doesn't say which commit these belong to.
        posts.append(new_post(comment, comment["created_at"], None, GENERAL))
    posts = [post for post in posts if printable(post["comment"]["text"]).strip()]
    return sorted(posts, key=lambda post: post["time"])


def find_accounts(account, reviews, comments, conversation):
    """Returns the account, and the other one if a review and its comments on lines have two."""
    everyone = {login(item) for item in reviews + comments + conversation}
    accounts = {name for name in everyone if name.lower() == account.lower()}
    authors = {review["id"]: login(review) for review in reviews}
    for comment in comments:
        pair = {login(comment), authors.get(comment["pull_request_review_id"], login(comment))}
        if pair & accounts:
            accounts |= pair
    return sorted(accounts)


def account_names(accounts):
    names = []
    for account in accounts:
        # People often write an app like table[bot] as @table. Without the @, it can be a normal word.
        names += [account, "@" + account.removesuffix("[bot]").lower()]
    return names


def replace_names(text, counts, code_name):
    """Puts the code name in place of every name, and counts how often."""
    for name in sorted(counts, key=len, reverse=True):
        # Only whole words. An underscore ends one too, like in robin_images, and so does a code like %20 in a link.
        pattern = rf"(?:(?<![^\W_])|(?<=%..)){re.escape(name)}(?![^\W_])"
        # Table can be a name where table is just a word, so a capital letter has to be the same.
        flags = re.IGNORECASE if name == name.lower() else 0
        # With a function, a backslash in the code name stays a backslash.
        text, count = re.subn(pattern, lambda match: code_name, text, flags=flags)
        counts[name] += count
    return text


def count_words(names, comments):
    """Counts every name wherever it still is, even inside other words, so a person can see what was missed."""
    texts = " ".join(comment["text"] for comment in comments).lower()
    words = [name.removesuffix("[bot]").lower() for name in names]
    return {word: texts.count(word) for word in words}


def time_of(post):
    return post["time"][:16].replace("T", " ")


def listed(counts):
    return ", ".join(f"{name} ({count})" for name, count in counts.items()) or "none"


def new_paths(args, reviews, name):
    """Returns the paths for the review and for what GitHub sent, if neither the run nor the link was used before."""
    review_path, raw_path = args.reviews / f"{name}.json", args.raw / f"{name}-github.json"
    same_run = [path for path, review in reviews.items() if run_name(review) == name]
    for path in [*same_run, review_path, raw_path]:
        if path.exists():
            sys.exit(f"{path} is already there, and fetch never overwrites a file")
    for path in args.raw.glob("*-github.json"):
        if read_json(path)["pull_request"] == args.link:
            sys.exit(f"{path} is from the same pull request, but every run needs its own")
    return review_path, raw_path


def download(link, head):
    """Returns everything that GitHub sends about the pull request, if the commit is part of it."""
    token = read_key("GRADER_GITHUB_TOKEN")
    project, number = link.removeprefix("https://github.com/").split("/pull/")
    pull = f"/repos/{project}/pulls/{number}"
    commits = get_all(f"{pull}/commits", token)
    if head not in [commit["sha"] for commit in commits]:
        sys.exit(
            f"{head} isn't a commit in this pull request\n"
            "Check the link, and head_commit in the answer key. After a force push, the old commits are gone too"
        )
    return {
        "pull_request": link,
        "commits": commits,
        "reviews": get_all(f"{pull}/reviews", token),
        "comments": get_all(f"{pull}/comments", token),
        "conversation": get_all(f"/repos/{project}/issues/{number}/comments", token),
    }


def check_posts(args, posts, others, head):
    """Stops when something doesn't fit, because a wrong review file looks just like a right one."""
    if posts and args.found_nothing:
        sys.exit(f"--found-nothing can't be right. Comments from {args.account}: {len(posts)}")
    if not posts and args.finished == "yes" and not args.found_nothing:
        sys.exit(
            f"There are no comments from {args.account}. Accounts that wrote some: {listed(others)}\n"
            "If the review really found nothing, add --found-nothing"
        )
    wrong = [post for post in posts if post["commit"] not in (None, head)]
    if wrong:
        sys.exit(
            f"Comments on another commit than {head}: {len(wrong)} of {len(posts)}, "
            f"such as {wrong[0]['link']} on {wrong[0]['commit']}"
        )


def fetch(args):
    if args.raw.samefile(args.reviews) or args.raw.samefile(args.keys):
        sys.exit("--raw needs a folder of its own, because the file that goes there has the real names in it")
    keys, reviews, problems = load_files(args.keys, args.reviews)
    if problems:
        print(*problems, sep="\n")
        return 1
    heads = {key["change_id"]: key["head_commit"] for key in keys.values()}
    if args.change not in heads:
        sys.exit(f"There's no answer key for {args.change} in {args.keys}")
    head = heads[args.change]
    review = {
        "spec_version": "1.0",
        "change_id": args.change,
        "reviewer": args.reviewer,
        "run": args.run,
        "finished": args.finished == "yes",
        "comments": [],
    }
    review_path, raw_path = new_paths(args, reviews, run_name(review))
    raw = download(args.link, head)

    # A reply is part of a talk, and not part of the review.
    comments = [comment for comment in raw["comments"] if not comment.get("in_reply_to_id")]
    sent = raw["reviews"], comments, raw["conversation"]
    accounts = find_accounts(args.account, *sent)
    posts, others = [], Counter()
    for post in find_posts(*sent):
        if post["account"] in accounts:
            posts.append(post)
        else:
            others[post["account"]] += 1
    check_posts(args, posts, others, head)

    counts = dict.fromkeys(account_names(accounts) + args.names, 0)
    for n, post in enumerate(posts, 1):
        text = replace_names(post["comment"]["text"], counts, args.reviewer)
        review["comments"].append({"id": f"c{n}"} | post["comment"] | {"text": text})
    problems = check_review(review, review_path)
    if problems:
        print(*problems, sep="\n")
        return 1
    save(raw_path, raw)
    save(review_path, review)
    print(f"Comments saved in {review_path}: {len(posts)}")
    if posts:
        # A big gap can mean that the reviewer looked at the pull request twice.
        print(f"First comment: {time_of(posts[0])}, last comment: {time_of(posts[-1])} (UTC)")
    print(f"Accounts: {', '.join(accounts) or 'none'}")
    print(f"Other accounts, left out: {listed(others)}")
    print(f"Replaced with {args.reviewer}: {listed(counts)}")
    left = count_words(accounts + args.names, review["comments"])
    print(f"Still in the texts, maybe as a normal word or inside a longer one: {listed(left)}")
    return 0
