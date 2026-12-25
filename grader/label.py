import sys
from secrets import token_hex

from grader.files import load_files
from grader.question import build_message, printable, where_it_sits
from grader.saved import finished_runs, get_answers, get_labels, load_saved, new_labels, save
from grader.scoring import score_run

# A person has to go by the same rules as the judge, so these are the words from its instructions.
RULES = """\
The issue is real, so don't judge whether it matters. Use only the text
you're given, and don't guess what the reviewer may have meant. The examples
that count and don't count show where the line is, but they aren't a full
list. Trust the line that says whether the comment sits on a listed place.

A comment describes the issue only if all three are true:
1. It says something is wrong. It warns, asks for a change, shows corrected
   code, or asks a question that names the problem.
2. It's about the same code. It sits on a listed place, or its words make
   clear which code it means.
3. It's the same problem. It names the specific thing that's wrong, such as
   the value, the condition, the call or the missing step. Or it names the
   specific bad result, without blaming a wrong cause for it.

For a "yes":
- The wording and the numbers can differ from the known issue.
- One matching point in a long comment is enough.
- A wrong suggested fix doesn't matter. If the cause is right, a wrong
  result doesn't matter either.
- Ignore how sure or how serious the comment sounds.

It explains the cause only if it does that in words. It doesn't if it only
names the bad result, only says that something is wrong, or only shows or
asks for the right version.
"""

REASONS = {
    "wrong_cause": "it sees the bad result, but blames a wrong cause for it",
    "said_fine": "it notices the problem, but says it's fine",
    "unclear_place": "it describes the right problem, but you can't tell which code it means",
    "vague": "it warns about this code or asks the author to check it, but doesn't say what's wrong",
    "different": "anything else, such as a different problem in the same code, a plain description of the change, "
                 "general advice, style or praise",
}
GROUPS = {
    "real": "a real problem that the answer key doesn't have",
    "false": "it says something is wrong, but it isn't",
    "other": "style, praise, a question or a description",
}


class Skipped(Exception):
    pass


def load_runs(keys, reviews, labels_folder, answers_folder):
    """Returns every finished run with its labels, and a list of problems."""
    runs, problems = finished_runs(keys, reviews), []
    for run in runs:
        path, saved, changed = load_saved(run, labels_folder, "labels")
        problems += changed
        run["path"], run["saved"] = path, saved or new_labels(run)
        # Without the judge's answers, every question needs a person.
        run["answers"] = {(item["issue"], item["comment"]): [] for item in run["saved"]["questions"]}
        if answers_folder:
            path, saved, changed = load_saved(run, answers_folder, "answers")
            problems += changed
            if len(get_answers(saved)) < len(run["answers"]):
                problems.append(f"{path}: the judge hasn't answered everything yet")
            run["answers"] = get_answers(saved)
    return runs, problems


def open_items(runs):
    """Returns the questions that need a person, and the unlisted comments that nobody has sorted."""
    items = []
    for run in runs:
        results, unlisted = score_run(run["key"], run["review"], run["answers"], get_labels(run["saved"]))
        for comment in run["saved"]["comments"]:
            name = comment["comment"]
            for question in run["saved"]["questions"]:
                if question["comment"] == name and results[question["issue"]]["verdicts"][name] == "needs a person":
                    items.append((run, question))
            if name in unlisted and not comment["label"]:
                items.append((run, comment))
    return items


def full_name(run, item):
    if "issue" in item:
        return f"{run['name']} {item['issue']} {item['comment']}"
    return f"{run['name']} {item['comment']}"


def ask(question, allowed):
    while True:
        reply = input(f"{question} ({'/'.join(allowed)}/s) ").strip().lower()
        if reply == "s":
            raise Skipped
        if reply in allowed:
            return reply
        print(f"That doesn't work here and wasn't saved. Type only one of these: {', '.join(allowed)} or s")


def pick(question, options):
    """Shows the options with a number each, and returns the name of the one that was picked."""
    names = dict(zip("12345", options))
    for number, name in names.items():
        print(f"{number}  {name}: {options[name]}")
    return names[ask(question, names)]


def show(run, item):
    comment = run["comments"][item["comment"]]
    # With a random code, a comment can't contain the line that ends it.
    code = token_hex(2)
    if "issue" in item:
        text = build_message(run["issues"][item["issue"]], comment, code)
    else:
        text = f"Where it sits: {where_it_sits(comment)}\nCOMMENT-{code}\n{comment['text']}\nCOMMENT-{code}"
    print(printable(f"\n{full_name(run, item)}\n\n{text}\n"))


def ask_label(item):
    if "issue" not in item:
        return pick("What is this comment?", GROUPS)
    if ask("Does the comment describe this issue?", ["y", "n"]) == "n":
        return {"answer": "no", "why_not": pick("Why not? Pick the first reason that fits", REASONS), "says_why": None}
    says_why = ask("Does it explain the cause in words?", ["y", "n"]) == "y"
    return {"answer": "yes", "why_not": None, "says_why": says_why}


def label_one(run, item):
    show(run, item)
    old, new = item["label"], ask_label(item)
    if old and new != old:
        while not (reason := input("Why do you change it? ").strip()):
            print("The reason can't be empty. Type a few words.")
        item["old_labels"].append({"label": old, "reason": reason})
    item["label"] = new
    save(run["path"], run["saved"])


def label_open(runs):
    skipped = []
    while True:
        items = open_items(runs)
        todo = [(run, item) for run, item in items if full_name(run, item) not in skipped]
        if not todo:
            return
        print(f"\nStill open: {len(items)}")
        run, item = todo[0]
        try:
            label_one(run, item)
        except Skipped:
            skipped.append(full_name(run, item))


def find_label(runs, name):
    for run in runs:
        for item in run["saved"]["questions"] + run["saved"]["comments"]:
            if item["label"] and full_name(run, item) == name:
                return run, item
    sys.exit(f"There's no label for {name}")


def mark_practice(runs, name):
    for run in runs:
        if run["name"] == name and run["path"].exists():
            run["saved"]["practice"] = True
            save(run["path"], run["saved"])
            print(f"{run['path']} is practice now")
            return
    sys.exit(f"There are no labels for {name}")


def label(keys_folder, reviews_folder, labels_folder, answers_folder, again, practice):
    keys, reviews, problems = load_files(keys_folder, reviews_folder)
    if not problems:
        runs, problems = load_runs(keys, reviews, labels_folder, answers_folder)
    if problems:
        print(*problems, sep="\n")
        return 1
    if practice:
        mark_practice(runs, practice)
        return 0

    print(RULES)
    try:
        if again:
            label_one(*find_label(runs, " ".join(again)))
        else:
            print("Every answer is saved right away. Type s to skip a question, and press Ctrl+C to stop.")
            label_open(runs)
    except Skipped:
        print("The label stays as it is")
    except (KeyboardInterrupt, EOFError):
        print("\nStopped")
        # The last label may not be saved yet, so count what's in the files.
        runs, _ = load_runs(keys, reviews, labels_folder, answers_folder)
    left = len(open_items(runs))
    print(f"\nStill open: {left}")
    return 1 if left else 0
