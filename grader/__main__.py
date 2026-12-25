import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from grader.compare import compare
from grader.fetch import fetch
from grader.files import check
from grader.grade import grade
from grader.judges import ApiJudge, ClaudeJudge, FakeJudge
from grader.label import label
from grader.report import report


def folder(name):
    path = Path(name)
    if not path.is_dir():
        raise argparse.ArgumentTypeError(f"{name} is not a folder")
    return path


def number(text):
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError("must be a whole number, 1 or higher")
    return int(text)


def address(text):
    url = urlsplit(text)
    if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"):
        raise argparse.ArgumentTypeError("must start with https://, or others could read your key on the way")
    if "@" in text or "?" in text:
        raise argparse.ArgumentTypeError('must not have an "@" or a "?" in it, because a key there would be saved')
    return text.rstrip("/")


def pull_request(link):
    match = re.match(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+(?!\w)", link)
    if not match:
        raise argparse.ArgumentTypeError("must look like https://github.com/example/shop/pull/12")
    # GitHub ignores upper and lower case, and what comes after the number is only a part of the page.
    return match[0].lower()


def name(text):
    # An empty name would be found everywhere.
    if not text:
        raise argparse.ArgumentTypeError("must not be empty")
    return text


def main():
    parser = argparse.ArgumentParser(prog="python -m grader")
    commands = parser.add_subparsers(dest="command", required=True)
    check_command = commands.add_parser("check", help="list what's wrong with the answer keys and reviews")
    fetch_command = commands.add_parser("fetch", help="get one review from a pull request on GitHub")
    label_command = commands.add_parser("label", help="answer the same questions as the judge, one at a time")
    grade_command = commands.add_parser("grade", help="ask the judge and save its answers")
    compare_command = commands.add_parser("compare", help="show how often the judge's answers match your labels")
    report_command = commands.add_parser("report", help="write the report for one reviewer")
    for command in check_command, fetch_command, label_command, grade_command, compare_command, report_command:
        command.add_argument("--keys", type=folder, required=True, help="folder with the answer keys")
        command.add_argument("--reviews", type=folder, required=True, help="folder with the reviews")
    fetch_command.add_argument(
        "--raw", type=folder, required=True, help="folder for what GitHub sent, which has the real names in it",
    )
    fetch_command.add_argument("--change", required=True, help="the answer key it's for: C01")
    fetch_command.add_argument(
        "--link", type=pull_request, required=True, help="the pull request: https://github.com/example/shop/pull/12",
    )
    fetch_command.add_argument("--account", required=True, help="the reviewer's account name on GitHub")
    fetch_command.add_argument("--reviewer", required=True, help="the reviewer's code name: R1")
    fetch_command.add_argument("--run", type=number, required=True, help="the number of the run: 1")
    fetch_command.add_argument("--finished", choices=["yes", "no"], required=True, help="did it run to the end?")
    fetch_command.add_argument("--found-nothing", action="store_true", help="the review really left no comments")
    fetch_command.add_argument(
        "--names", nargs="+", type=name, default=[], metavar="NAME", help="more names to replace, like the product's",
    )
    label_command.add_argument("--labels", type=folder, required=True, help="folder for your labels")
    only_one = label_command.add_mutually_exclusive_group()
    only_one.add_argument(
        "--answers", type=folder, help="folder with the judge's answers, to get only the questions it left open",
    )
    only_one.add_argument(
        "--again", nargs="+", metavar="NAME", help="change one label, named as on the screen: C01-R1-run1 C01-1 c1",
    )
    only_one.add_argument("--practice", metavar="RUN", help="mark the labels of one run as practice: C01-R1-run1")
    grade_command.add_argument("--answers", type=folder, required=True, help="folder for the judge's answers")
    grade_command.add_argument(
        "--address", type=address, help="provider to ask with your own API key, such as https://api.openai.com/v1",
    )
    grade_command.add_argument("--model", help="the judge, claude-sonnet-5-6 if left out, but required with --address")
    grade_command.add_argument("--fake", type=Path, help="file with replies, to try it without a real judge")
    grade_command.add_argument("--parallel", type=number, default=4, help="calls at the same time, 4 if left out")
    grade_command.add_argument("--yes", action="store_true", help="start without asking first")
    for command in compare_command, report_command:
        command.add_argument("--answers", type=folder, required=True, help="folder with the judge's answers")
        command.add_argument("--labels", type=folder, required=True, help="folder with your labels")
    report_command.add_argument("--reports", type=folder, required=True, help="folder for the reports")
    report_command.add_argument("--reviewer", required=True, help="the reviewer's code name: R1")
    args = parser.parse_args()
    if args.command == "check":
        return check(args.keys, args.reviews)
    if args.command == "fetch":
        return fetch(args)
    if args.command == "label":
        return label(args.keys, args.reviews, args.labels, args.answers, args.again, args.practice)
    if args.command == "compare":
        return compare(args.keys, args.reviews, args.answers, args.labels)
    if args.command == "report":
        return report(args)
    if args.address and not args.model:
        grade_command.error("--address needs --model too, because there's no default model for it")
    if args.fake:
        judge = FakeJudge(args.fake)
    elif args.address:
        judge = ApiJudge(args.address, args.model)
    else:
        judge = ClaudeJudge(args.model or "claude-sonnet-5-6")
    return grade(args.keys, args.reviews, args.answers, judge, args.parallel, args.yes)


if __name__ == "__main__":
    sys.exit(main())
