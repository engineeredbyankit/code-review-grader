import re

from grader.compare import judge_text
from grader.question import WHY_NOT, where_it_sits

# A link ends before a space, a tag or a quote mark. The punctuation after it doesn't belong to it, and a ")" only does
# when there's a "(" for it.
CHAR = r"""[^\s<>()"“”’`]"""
LINK = rf"(?:https?|ftp)://(?:{CHAR}|\({CHAR}*\))+(?<![.,:;!?'*_~\]])"
# GitHub also makes a link out of "www.", unless the dot has a backslash.
SIGN = r"[\\`*_~\[<&$]|(?<=www)\."


def escape(text):
    """Writes a text on one line as plain text, except that links still work."""
    def safe(match):
        # In a link, a backslash would become a part of the address. Between < and >, every sign stays as it is.
        return f"<{match[0]}>" if match[1] else "\\" + match[0]

    return re.sub(f"({LINK})|{SIGN}", safe, " ".join(str(text).split()), flags=re.IGNORECASE)


def block(text):
    """Shows a text as it is, because Markdown and HTML mean nothing inside a code block."""
    text = re.sub(r"\r\n?", "\n", text)
    # The block ends at a line with as many backticks as its first one, so it needs more than the text has.
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}text\n{text}\n{fence}"


def table(header, rows):
    if not rows:
        return "None"
    lines = [header, ["---"] * len(header), *rows]
    # A | would end the cell, even inside a link.
    return "\n".join("| " + " | ".join(escape(cell).replace("|", r"\|") for cell in line) + " |" for line in lines)


def bullets(lines):
    return "\n".join(f"- {escape(line)}" for line in lines)


def where_text(comment):
    """The judge gets "lines 20 to 20" for a single line, but here it's "line 20"."""
    if comment["kind"] == "line" and comment["start_line"] == comment["end_line"]:
        return f"{comment['file']}, {comment['version']} the change, line {comment['start_line']}"
    return where_it_sits(comment)


def full_comment(item, words=""):
    comment = item["comment"]
    return [escape(f"{item['run']} {comment['id']}{words}: {where_text(comment)}"), block(comment["text"])]


def run_text(result):
    """Says what one run did with an issue, and which comments decided that."""
    if not result:
        return "no review"
    name, verdicts = result["result"], result.get("verdicts")
    if name == "caught":
        notes = f" ({', '.join(result['notes'])})" if result["notes"] else ""
        return "caught by " + ", ".join(comment for comment in verdicts if verdicts[comment] == "yes") + notes
    if name == "needs a person":
        return "needs a person for " + ", ".join(comment for comment in verdicts if verdicts[comment] == name)
    if name == "close":
        close = [comment for comment in verdicts if verdicts[comment] in WHY_NOT]
        return "close, " + ", ".join(f"{comment} ({verdicts[comment].replace('_', ' ')})" for comment in close)
    return name


def title_part(summary):
    reviewer, check = escape(summary["reviewer"]), summary["judge_check"]
    parts = [f"# {reviewer}, {summary['status']}"]
    # If the judge didn't decide anything, it doesn't matter how good it is.
    if summary["answers"]["judge"] and not check["enough"]:
        parts.append(
            f"**Judge not checked enough:** {check['labelled_results']} labelled results ({check['needed']} needed), "
            f"{check['caught']} caught and {check['close_or_missed']} close or missed "
            f"({check['needed_of_each']} needed of each). "
            f"{check['for_this_reviewer']} of the results are for {reviewer}."
        )
    return parts


def judge_part(summary):
    judge, answers, check = summary["judge"], summary["answers"], summary["judge_check"]
    lines = [
        f"Judge: {judge_text(judge) if judge else 'none'}",
        f"Answers: {answers['judge']} from the judge, {answers['person']} from a person, {answers['open']} still open",
    ]
    if judge:
        lines.append(
            f"The judge matched a person in {check['matches']} of {check['labelled_answers']} answers, "
            "for all reviewers and without the practice files"
        )
    if len(summary["claude_versions"]) > 1:
        lines.append(f"The answers are from several versions of claude: {', '.join(summary['claude_versions'])}")
    return ["## Judge", bullets(lines)]


def score_text(score):
    if score["range"]:
        low, high = score["range"]
        return f"**Caught {score['caught']} of {score['issues']} known issues** (95% range {low:.0%} to {high:.0%})"
    if score["issues"]:
        return (
            f"**Caught {score['caught']}, not caught {score['not_caught']}, still open {score['open']}, "
            f"of {score['issues']} known issues**"
        )
    return "There are no known issues, so there's no score."


def score_part(summary):
    unlisted = summary["unlisted"]
    return [
        "## Score",
        score_text(summary["score"]),
        # Without this line, a reviewer with a lot of wrong comments would look good.
        f"Unlisted comments: {unlisted['all']} in {summary['finished_runs']} finished runs, "
        f"{summary['unlisted_per_run']} per run. "
        f"Sorted as false: {unlisted['false']}, not sorted yet: {unlisted['not_sorted']}.",
        table(["Severity", "Caught", "Not caught", "Still open", "Known issues"], [
            [severity, counts["caught"], counts["not_caught"], counts["open"], counts["issues"]]
            for severity, counts in summary["severity"].items()
        ]),
    ]


def issues_part(summary):
    runs = sorted({run for issue in summary["issues"] for run in issue["by_run"]})
    rows = []
    for issue in summary["issues"]:
        overall = issue["overall"]
        cells = [run_text(issue["by_run"].get(run)) for run in runs]
        count = f"{overall['caught']} of {overall['runs']} runs"
        rows.append([issue["id"], issue["severity"], *cells, overall["result"], count])
    header = ["Issue", "Severity", *[f"Run {run}" for run in runs], "Overall", "Caught in"]
    parts = ["## Known issues", table(header, rows)]
    # The next part explains the issues that weren't caught.
    others = [issue for issue in summary["issues"] if issue["overall"]["result"] != "not caught"]
    if others:
        parts.append(bullets(f"{issue['id']}: {issue['problem']}" for issue in others))
    return parts


def close_part(summary):
    parts = []
    for issue in summary["issues"]:
        if issue["overall"]["result"] != "not caught":
            continue
        parts.append("### " + escape(f"{issue['id']}, {issue['severity']} severity"))
        parts.append(bullets([f"Problem: {issue['problem']}", f"Result: {issue['result']}"]))
        for item in issue["close_comments"]:
            parts += full_comment(item, f" ({item['reason'].replace('_', ' ')})")
        if not issue["close_comments"]:
            parts.append("No comment came close.")
    return ["## Close and missed issues", *(parts or ["None"])]


def unlisted_part(summary):
    parts = ["## Unlisted comments", table(["Run", "Unlisted", "Real", "False", "Other", "Not sorted yet"], [
        [run, counts["all"], counts["real"], counts["false"], counts["other"], counts["not_sorted"]]
        for run, counts in summary["unlisted_by_run"].items()
    ])]
    for group, items in summary["sorted_comments"].items():
        if items:
            parts.append(f"### Sorted as {group}")
        for item in items:
            parts += full_comment(item)
    return parts


def unfinished_part(summary):
    parts = ["## Runs that didn't finish", bullets(summary["not_finished"]) or "None"]
    if summary["no_review"]:
        parts.append(escape(f"Changes without a review: {', '.join(summary['no_review'])}"))
    return parts


def to_markdown(summary):
    parts = [
        *title_part(summary), *judge_part(summary), *score_part(summary), *issues_part(summary),
        *close_part(summary), *unlisted_part(summary), *unfinished_part(summary),
    ]
    # In a terminal, a control character could change or hide the rest of the report, and half an emoji can't be saved.
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]", "\ufffd", "\n\n".join(parts) + "\n")
