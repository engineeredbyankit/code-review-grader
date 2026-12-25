from secrets import token_hex

from grader.files import load_files
from grader.question import build_message, printable
from grader.saved import finished_runs, get_answers, get_labels, load_saved, same_model
from grader.scoring import score_issue, settle
from grader.stats import kappa


def full_name(saved, names):
    if saved["answered_by"]:
        return saved["answered_by"]
    # No name came back if everything was refused, and then it can be any date of the name that was asked for.
    asked = saved["judge"]["model"]
    for name in names:
        if same_model(asked, name):
            return name
    return asked


def name_judges(runs):
    """Adds the judge to every run, with the full name of the model."""
    names = [run["answers"]["answered_by"] for run in runs if run["answers"]["answered_by"]]
    for run in runs:
        run["judge"] = run["answers"]["judge"] | {"model": full_name(run["answers"], names)}


def other_judges(runs):
    """Returns a problem for everything that differs from the judge of the first run."""
    return [
        f"{run['path']}: another judge than in {runs[0]['path']}, {part} {value} instead of {runs[0]['judge'][part]}"
        for run in runs
        for part, value in run["judge"].items()
        if value != runs[0]["judge"][part]
    ]


def load_runs(keys, reviews, answers_folder, labels_folder):
    """Returns every finished run with its answers and its labels, and a list of problems."""
    runs, problems = finished_runs(keys, reviews), []
    for run in runs:
        run["path"], run["answers"], changed = load_saved(run, answers_folder, "answers")
        _, run["labels"], also_changed = load_saved(run, labels_folder, "labels")
        problems += changed + also_changed
    return runs, problems


def judge_text(judge):
    settings = "".join(f", {name} {value}" for name, value in judge["settings"].items())
    return f"{judge['model']}{settings}, instructions version {judge['instructions_version']}"


def yes_or_no(verdict):
    """Only yes or no counts, so every reason for a no is the same, and close is the same as missed."""
    if verdict == "needs a person":
        return verdict
    return "yes" if verdict in ("yes", "caught") else "no"


def answer_pairs(run):
    """Returns what the judge and the person say to every question that both have answered."""
    answers = get_answers(run["answers"])
    return {
        question: (yes_or_no(settle(answers[question])), label["answer"])
        for question, label in get_labels(run["labels"]).items()
        if question in answers
    }


def result_pairs(run):
    """Returns the same for the result of every issue where both have answered all questions about it."""
    both, answers = answer_pairs(run), get_answers(run["answers"])
    labels = {question: [label] for question, label in get_labels(run["labels"]).items()}
    comments = run["review"]["comments"]
    pairs = []
    for issue in run["key"]["issues"]:
        if all((issue["id"], comment["id"]) in both for comment in comments):
            # Each side only from its own answers. With the labels mixed in, the two would always match.
            judge = score_issue(issue, comments, answers)["result"]
            person = score_issue(issue, comments, labels)["result"]
            pairs.append((yes_or_no(judge), yes_or_no(person)))
    return pairs


def all_answer_pairs(runs):
    return [pair for run in runs for pair in answer_pairs(run).values()]


def all_result_pairs(runs):
    return [pair for run in runs for pair in result_pairs(run)]


def only_decided(pairs):
    """Leaves out what the judge left for a person."""
    return [(judge, person) for judge, person in pairs if judge != "needs a person"]


def count_matches(pairs):
    """Returns how many of the decided pairs match, and how many decided pairs there are."""
    decided = only_decided(pairs)
    return sum(judge == person for judge, person in decided), len(decided)


def print_mismatches(run):
    answers = get_answers(run["answers"])
    practice = " (practice)" if run["labels"]["practice"] else ""
    for (issue, comment), (judge, person) in answer_pairs(run).items():
        if judge in (person, "needs a person"):
            continue
        message = build_message(run["issues"][issue], run["comments"][comment], token_hex(2))
        reasons = "\n".join(f"- {answer['reason']}" for answer in answers[issue, comment])
        print(printable(
            f"{run['name']} {issue} {comment}{practice}\nThe judge says {judge}, the person says {person}.\n\n"
            f"{message}\n\nThe judge's reasons:\n{reasons}\n"
        ))


def print_numbers(name, pairs):
    matches, decided = count_matches(pairs)
    value = kappa(only_decided(pairs))
    agreement = "can't be worked out" if value is None else f"{value:.2f}"
    print(f"{name}: {matches} of {decided} match, kappa {agreement}")
    print(f"  Too generous: {pairs.count(('yes', 'no'))}")
    print(f"  Too strict: {pairs.count(('no', 'yes'))}")
    print(f"  Left for a person: {len(pairs) - decided}")


def print_group(runs):
    answers = all_answer_pairs(runs)
    labels = sum(len(get_labels(run["labels"])) for run in runs)
    changed = [question for run in runs for question in run["labels"]["questions"] if question["old_labels"]]
    print_numbers("Answers", answers)
    print_numbers("Results", all_result_pairs(runs))
    print(f"Changed labels: {len(changed)}")
    print(f"Labels without an answer from the judge: {labels - len(answers)}")


def compare(keys_folder, reviews_folder, answers_folder, labels_folder):
    keys, reviews, problems = load_files(keys_folder, reviews_folder)
    if not problems:
        runs, problems = load_runs(keys, reviews, answers_folder, labels_folder)
        runs = [run for run in runs if run["labels"]]
        graded = [run for run in runs if run["answers"]]
        name_judges(graded)
        problems += other_judges(graded)
    if problems:
        print(*problems, sep="\n")
        return 1
    if not graded:
        print("There's no run yet with both labels and answers from the judge")
        return 1

    for run in graded:
        print_mismatches(run)
    print(f"Judge: {judge_text(graded[0]['judge'])}\n")
    print_group([run for run in runs if not run["labels"]["practice"]])
    practice = [run for run in runs if run["labels"]["practice"]]
    if practice:
        print("\nPractice files")
        print_group(practice)
    return 0
