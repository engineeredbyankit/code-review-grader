import sys

from grader.compare import all_answer_pairs, all_result_pairs, count_matches, load_runs, name_judges, other_judges
from grader.files import load_files, run_name
from grader.markdown import to_markdown
from grader.question import WHY_NOT
from grader.saved import get_answers, get_labels, save
from grader.scoring import combine_runs, score_run
from grader.stats import wilson_range

# The judge is only checked enough with this many labelled results, and with this many of both kinds.
NEEDED = 30
NEEDED_OF_EACH = 10


def find_missing(runs):
    """Returns a problem if there are questions that neither the judge nor a person has answered."""
    missing = {}
    for run in runs:
        answered = get_answers(run["answers"]) | get_labels(run["labels"])
        missing[run["name"]] = len(run["issues"]) * len(run["comments"]) - len(answered)
    if not any(missing.values()):
        return []
    where = ", ".join(f"{count} in {name}" for name, count in missing.items() if count)
    return [f"Questions without an answer from the judge or a person: {sum(missing.values())} ({where})"]


def count_answers(runs):
    """Counts the questions that the judge settled, that a person answered, and that still need a person."""
    results = [result for run in runs for result in run["results"].values()]
    verdicts = [verdict for result in results for verdict in result["verdicts"].values()]
    person = sum(len(get_labels(run["labels"])) for run in runs)
    still_open = verdicts.count("needs a person")
    return {"judge": len(verdicts) - person - still_open, "person": person, "open": still_open}


def claude_versions(runs):
    answers = [answer for run in runs for three in get_answers(run["answers"]).values() for answer in three]
    return sorted({answer["claude_version"] or "unknown" for answer in answers if "claude_version" in answer})


def check_judge(judge, reviewer, runs):
    """Counts what the labels say about this judge. They're for all reviewers, but without the practice files."""
    labelled = [
        run for run in runs
        if run["labels"] and not run["labels"]["practice"] and run["answers"] and run["judge"] == judge
    ]
    own = [run for run in labelled if run["review"]["reviewer"] == reviewer]
    matches, answers = count_matches(all_answer_pairs(labelled))
    results = [person for _, person in all_result_pairs(labelled)]
    caught, not_caught = results.count("yes"), results.count("no")
    return {
        "labelled_answers": answers,
        "matches": matches,
        "labelled_results": len(results),
        "needed": NEEDED,
        "caught": caught,
        "close_or_missed": not_caught,
        "needed_of_each": NEEDED_OF_EACH,
        "for_this_reviewer": len(all_result_pairs(own)),
        "enough": len(results) >= NEEDED and min(caught, not_caught) >= NEEDED_OF_EACH,
    }


def score_issues(key, reviews, runs):
    """Returns the known issues of one change, with their results and with the comments that came close."""
    change = key["change_id"]
    runs = [run for run in runs if run["review"]["change_id"] == change]
    unfinished = [review for review in reviews if review["change_id"] == change and not review["finished"]]
    issues = []
    for issue in key["issues"]:
        results = {run["review"]["run"]: run["results"][issue["id"]] for run in runs}
        close = [
            {"run": run["name"], "reason": verdict, "comment": run["comments"][comment]}
            for run in runs
            for comment, verdict in run["results"][issue["id"]]["verdicts"].items()
            if verdict in WHY_NOT
        ]
        issues.append({
            "id": issue["id"],
            "severity": issue["severity"],
            "problem": issue["problem"],
            "result": issue["result"],
            "overall": combine_runs([result["result"] for result in results.values()]),
            "by_run": results | {review["run"]: {"result": "not finished"} for review in unfinished},
            "close_comments": close,
        })
    return issues


def count_issues(issues):
    results = [issue["overall"]["result"] for issue in issues]
    caught, not_caught = results.count("caught"), results.count("not caught")
    return {
        "issues": len(issues),
        "caught": caught,
        "not_caught": not_caught,
        "open": len(issues) - caught - not_caught,
    }


def sort_unlisted(run, unlisted):
    """Returns the unlisted comments, each with the group that a person put it in, or None."""
    labels = run["labels"]["comments"] if run["labels"] else []
    groups = {item["comment"]: item["label"] for item in labels}
    return [{"run": run["name"], "group": groups.get(name), "comment": run["comments"][name]} for name in unlisted]


def count_groups(comments):
    groups = [comment["group"] for comment in comments]
    return {
        "all": len(groups),
        "real": groups.count("real"),
        "false": groups.count("false"),
        "other": groups.count("other"),
        "not_sorted": groups.count(None),
    }


def summarize(reviewer, judge, keys, reviews, own, runs):
    """Returns everything that's in the report. It goes in the JSON file, and the Markdown is written from it."""
    issues = [issue for key in keys for issue in score_issues(key, reviews, own)]
    score = count_issues(issues)
    score["range"] = None
    if issues and not score["open"]:
        score["range"] = [round(end, 2) for end in wilson_range(score["caught"], score["issues"])]
    unlisted = [comment for run in own for comment in run["unlisted"]]
    changes = [review["change_id"] for review in reviews]
    return {
        "reviewer": reviewer,
        "status": "draft" if score["open"] else "final",
        "judge": judge,
        "claude_versions": claude_versions(own),
        "answers": count_answers(own),
        "judge_check": check_judge(judge, reviewer, runs),
        "score": score,
        "severity": {
            severity: count_issues([issue for issue in issues if issue["severity"] == severity])
            for severity in ("high", "medium", "low")
        },
        "issues": issues,
        "finished_runs": len(own),
        "unlisted": count_groups(unlisted),
        "unlisted_per_run": round(len(unlisted) / len(own), 1) if own else 0,
        "unlisted_by_run": {run["name"]: count_groups(run["unlisted"]) for run in own},
        "sorted_comments": {
            group: [comment for comment in unlisted if comment["group"] == group] for group in ("real", "false")
        },
        "not_finished": [run_name(review) for review in reviews if not review["finished"]],
        "no_review": [key["change_id"] for key in keys if key["change_id"] not in changes],
    }


def report(args):
    keys, reviews, problems = load_files(args.keys, args.reviews)
    if not problems:
        runs, problems = load_runs(keys, reviews, args.answers, args.labels)
    if problems:
        print(*problems, sep="\n")
        return 1
    reviews = [review for review in reviews.values() if review["reviewer"] == args.reviewer]
    if not reviews:
        sys.exit(f"There's no review from {args.reviewer} in {args.reviews}")

    own = [run for run in runs if run["review"]["reviewer"] == args.reviewer]
    others = [run for run in runs if run["review"]["reviewer"] != args.reviewer]
    # A file where everything was refused gets the first name that fits, so the names of this reviewer come first.
    name_judges([run for run in own + others if run["answers"]])
    graded = [run for run in own if run["answers"]]
    problems = other_judges(graded) + find_missing(own)
    if problems:
        print(*problems, sep="\n")
        return 1

    for run in own:
        answers, labels = get_answers(run["answers"]), get_labels(run["labels"])
        run["results"], unlisted = score_run(run["key"], run["review"], answers, labels)
        run["unlisted"] = sort_unlisted(run, unlisted)
    judge = graded[0]["judge"] if graded else None
    summary = summarize(args.reviewer, judge, keys.values(), reviews, own, runs)
    path = args.reports / f"{args.reviewer}-report.md"
    path.write_text(to_markdown(summary), encoding="utf-8")
    save(args.reports / f"{args.reviewer}-report.json", summary)
    print(f"{args.reviewer}, {summary['status']}. The report is in {path}")
    return 0
