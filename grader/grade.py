from queue import SimpleQueue
from secrets import token_hex
from threading import Event, Thread

from grader.files import load_files
from grader.judges import CallFailed, JudgeError
from grader.question import build_message, printable, read_answer
from grader.saved import finished_runs, load_saved, missing, new_answers, same_model, save

# How many seconds to wait before each new try of a failed call.
WAITS = [2, 10]


def unsure(reason):
    return {"reason": reason, "quote": "", "answer": "unsure", "why_not": None, "says_why": None}


# Saved for all 3 answers of a question, because a blocked question shouldn't be sent again.
REFUSED = unsure("A safety check stopped this question, so it wasn't asked again")


def known_names(runs):
    """Returns the full name of the model from every file that has one already."""
    return [run["saved"]["answered_by"] for run in runs if run["saved"]["answered_by"]]


def load_runs(keys, reviews, answers_folder, judge):
    """Returns every finished run with the answers it already has, and a list of problems."""
    runs, problems = finished_runs(keys, reviews), []
    for run in runs:
        path, saved, changed = load_saved(run, answers_folder, "answers")
        problems += changed
        new = new_answers(run, judge)
        saved = saved or new
        # The full name, with the date, is still the same judge. No name came back if everything was refused.
        if saved["answered_by"] in (judge.model, None) and same_model(saved["judge"]["model"], judge.model):
            new["judge"]["model"] = saved["judge"]["model"]
        if saved["judge"] != new["judge"]:
            problems.append(f"{path}: the judge has changed since the first answers were saved")
        run["path"], run["saved"] = path, saved
    names = sorted(set(known_names(runs)))
    if len(names) > 1:
        problems.append(f"{answers_folder}: the answers are from different models, {' and '.join(names)}")
    return runs, problems


def open_questions(runs):
    return [(run, question) for run in runs for question in run["saved"]["questions"] if missing(question)]


def call(judge, message, stop):
    for seconds in WAITS:
        try:
            return judge.ask(message)
        except CallFailed:
            # wait() returns True as soon as another call has failed for good.
            if stop.wait(seconds):
                raise
    return judge.ask(message)


def check_model(name, judge, names):
    """Another date in the name is another judge, so it has to stay the same."""
    if not same_model(judge.model, name):
        raise JudgeError(f"{name} answered instead of {judge.model}")
    names.append(name)
    if name != names[0]:
        raise JudgeError(f"{name} answered, but before that it was {names[0]}")


def ask(judge, issue, comment, stop, names):
    """Returns the judge's answer, or None when no new call should start."""
    for _ in range(3):
        if stop.is_set():
            return None
        # With a random code, a comment can't contain the line that ends it.
        reply, model, extra = call(judge, build_message(issue, comment, token_hex(8)), stop)
        if reply is None:
            return REFUSED
        # An empty reply may not say who wrote it.
        if model is not None:
            check_model(model, judge, names)
        answer = read_answer(reply, comment)
        if answer:
            return answer | extra
    return unsure("3 bad answers in a row") | extra


def ask_all(judge, runs, parallel):
    """Asks for every missing answer. The threads only ask, and what they get is saved here, one at a time."""
    # All threads share this iterator, so each of them takes the next question.
    todo = iter(open_questions(runs))
    # All threads add the names they get to this list, and every name has to be the same as the first one.
    names = known_names(runs)
    results = SimpleQueue()
    stop = Event()
    errors = []

    def work():
        try:
            for run, question in todo:
                issue = run["issues"][question["issue"]]
                comment = run["comments"][question["comment"]]
                # One call after the other, so that no other one is running when a safety check stops the question.
                for _ in range(missing(question)):
                    answer = ask(judge, issue, comment, stop, names)
                    if answer:
                        results.put((run, question, answer))
                    if answer is REFUSED:
                        break
        except Exception as error:
            errors.append(error)
            stop.set()
        finally:
            results.put(None)

    try:
        for _ in range(parallel):
            # The program doesn't wait for daemon threads when it ends, so Ctrl+C works right away.
            Thread(target=work, daemon=True).start()
        for _ in range(parallel):
            # Every thread puts a None at its end.
            for run, question, answer in iter(results.get, None):
                if answer is REFUSED:
                    question["answers"] = [REFUSED] * 3
                    run["saved"]["refused"] += 1
                else:
                    question["answers"].append(answer)
                if names:
                    run["saved"]["answered_by"] = names[0]
                save(run["path"], run["saved"])
    finally:
        stop.set()
    if errors:
        raise errors[0]


def grade(keys_folder, reviews_folder, answers_folder, judge, parallel, yes):
    keys, reviews, problems = load_files(keys_folder, reviews_folder)
    if not problems:
        runs, problems = load_runs(keys, reviews, answers_folder, judge)
    if problems:
        print(*problems, sep="\n")
        return 1

    calls = sum(missing(question) for _, question in open_questions(runs))
    print(f"Calls: {calls}, judge: {judge.model}")
    try:
        if calls and not yes:
            reply = input("Start? (y/n) ")
            if reply.lower() not in ("y", "yes"):
                return 1
        ask_all(judge, runs, parallel)
    except JudgeError as error:
        # An error can quote the comment.
        print(printable(str(error)))
    except (KeyboardInterrupt, EOFError):
        print("\nStopped")
        # The last answer may not be saved yet, so count what's in the files.
        runs, _ = load_runs(keys, reviews, answers_folder, judge)
    left = len(open_questions(runs))
    refused = sum(run["saved"]["refused"] for run in runs)
    print(f"Questions left: {left}, refused answers: {refused}")
    return 1 if left else 0
