from statistics import mode

# A diff shows 3 lines around each change, so a comment can sit that far from the line it means.
MARGIN = 3


def on_listed_place(comment, issue):
    # Only line comments have a version, so the other kinds never match.
    return any(
        comment["file"] == place["file"]
        and comment["version"] == place["version"]
        and comment["start_line"] <= place["end_line"] + MARGIN
        and comment["end_line"] >= place["start_line"] - MARGIN
        for place in issue["places"]
    )


def settle(answers):
    """Returns "yes", "no" or "needs a person", or the reason if a no is close."""
    given = {answer["answer"] for answer in answers}
    if given == {"yes"}:
        return "yes"
    if given != {"no"}:
        return "needs a person"
    close = [answer["why_not"] for answer in answers if answer["why_not"] != "different"]
    if len(close) < len(answers) / 2:
        return "no"
    # If no reason came up more than the others, mode() takes the first one.
    return mode(close)


def says_why(answers):
    return mode(answer["says_why"] for answer in answers)


def score_issue(issue, comments, answers):
    verdicts = {comment["id"]: settle(answers[issue["id"], comment["id"]]) for comment in comments}
    catches = [comment for comment in comments if verdicts[comment["id"]] == "yes"]
    notes = []
    if catches:
        result = "caught"
        if not any(says_why(answers[issue["id"], comment["id"]]) for comment in catches):
            notes.append("didn't say why")
        if not any(on_listed_place(comment, issue) for comment in catches):
            notes.append("not on the listed lines")
    elif "needs a person" in verdicts.values():
        result = "needs a person"
    elif any(verdict != "no" for verdict in verdicts.values()):
        result = "close"
    else:
        result = "missed"
    return {"result": result, "notes": notes, "verdicts": verdicts}


def score_run(key, review, answers, labels):
    """Takes the judge's 3 answers and the person's label for each (issue ID, comment ID)."""
    # A label has the same fields as an answer, and it beats all three.
    answers = answers | {question: [label] for question, label in labels.items()}
    results = {issue["id"]: score_issue(issue, review["comments"], answers) for issue in key["issues"]}
    unlisted = [
        comment["id"]
        for comment in review["comments"]
        if all(result["verdicts"][comment["id"]] == "no" for result in results.values())
    ]
    return results, unlisted


def combine_runs(results):
    """Takes the result of one issue in every finished run."""
    caught = results.count("caught")
    # Comes first, because a person's answer can't make up for a missing run.
    if len(results) < 3:
        overall = "not enough runs"
    elif "needs a person" in results:
        overall = "needs a person"
    elif caught > len(results) / 2:
        overall = "caught"
    else:
        overall = "not caught"
    return {"result": overall, "caught": caught, "runs": len(results)}
