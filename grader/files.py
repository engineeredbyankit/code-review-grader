import json
import re
import sys


# A rule returns what's wrong with a value, or None if it's fine.


def text(value):
    if not isinstance(value, str):
        return "must be text"


def no_slash(value):
    # The value becomes part of a file name, where a slash would lead to another folder.
    if isinstance(value, str) and "/" in value:
        return "must not have a slash in it"
    return text(value)


def number(value):
    # isinstance() would let true and false through
    if type(value) is not int or value < 1:
        return "must be a whole number, 1 or higher"


def boolean(value):
    if not isinstance(value, bool):
        return "must be true or false"


def null(value):
    if value is not None:
        return "must be null for this kind of comment"


def commit(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        return "must be a full commit ID, 40 characters from 0-9 and a-f"


def texts(value):
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        return "must be a list of strings, none of them empty"


def objects(value):
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        return "must be a list of objects"


def one_of(*allowed):
    def rule(value):
        if value not in allowed:
            return "must be " + " or ".join(f'"{name}"' for name in allowed)

    return rule


KEY = {
    "spec_version": one_of("1.0"),
    "change_id": no_slash,
    "repo": text,
    "base_commit": commit,
    "head_commit": commit,
    "issues": objects,
}
ISSUE = {
    "id": text,
    "problem": text,
    "result": text,
    "places": objects,
    "counts": texts,
    "does_not_count": texts,
    "severity": one_of("high", "medium", "low"),
    "notes": text,
}
LINES = {
    "file": text,
    "version": one_of("after", "before"),
    "start_line": number,
    "end_line": number,
}
PLACE = LINES | {"name": text}

REVIEW = {
    "spec_version": one_of("1.0"),
    "change_id": no_slash,
    "reviewer": no_slash,
    "run": number,
    "finished": boolean,
    "comments": objects,
}
COMMENT = {
    "id": text,
    "kind": one_of("line", "file", "general"),
    "text": text,
}
NO_LINES = {"version": null, "start_line": null, "end_line": null}
COMMENT_PLACE = {
    "line": LINES,
    "file": {"file": text} | NO_LINES,
    "general": {"file": null} | NO_LINES,
}

CAN_BE_EMPTY = ["issues", "notes", "name", "comments"]


def check_fields(item, table, where):
    problems = []
    for field in table | item:
        if field not in table:
            problem = "is not a known field"
        elif field not in item:
            problem = None if field == "name" else "is missing"
        else:
            problem = table[field](item[field])
            if not problem and item[field] in ("", []) and field not in CAN_BE_EMPTY:
                problem = "is empty"
        if problem:
            problems.append(f"{where}, {field}: {problem}")

    start, end = item.get("start_line"), item.get("end_line")
    if isinstance(start, int) and isinstance(end, int) and end < start:
        problems.append(f"{where}, end_line: comes before start_line")
    return problems


def numbered(item, field):
    """The objects in a list with their numbers, or nothing if the list is wrong."""
    value = item.get(field)
    return enumerate(value, 1) if objects(value) is None else []


def repeated_ids(item, field, file):
    ids = [entry["id"] for _, entry in numbered(item, field) if "id" in entry]
    return [f'{file}, id: "{name}" is used more than once' for n, name in enumerate(ids) if name in ids[:n]]


def check_key(key, file):
    problems = check_fields(key, KEY, file)
    for n, issue in numbered(key, "issues"):
        where = f"{file}, issue {n}"
        problems += check_fields(issue, ISSUE, where)
        for m, place in numbered(issue, "places"):
            problems += check_fields(place, PLACE, f"{where}, place {m}")
    return problems + repeated_ids(key, "issues", file)


def check_review(review, file):
    problems = check_fields(review, REVIEW, file)
    for n, comment in numbered(review, "comments"):
        where = f"{file}, comment {n}"
        wrong_kind = COMMENT["kind"](comment.get("kind"))
        if wrong_kind:
            problems.append(f"{where}, kind: {wrong_kind}")
        else:
            problems += check_fields(comment, COMMENT | COMMENT_PLACE[comment["kind"]], where)
    return problems + repeated_ids(review, "comments", file)


def run_name(review):
    return f"{review['change_id']}-{review['reviewer']}-run{review['run']}"


def cross_check(keys, reviews):
    problems = []
    key_files, issue_files, run_files = {}, {}, {}
    for file, key in keys.items():
        first = key_files.setdefault(key["change_id"], file)
        if first != file:
            problems.append(f'{file}, change_id: "{key["change_id"]}" is also used in {first}')
        for issue in key["issues"]:
            first = issue_files.setdefault(issue["id"], file)
            if first != file:
                problems.append(f'{file}, id: "{issue["id"]}" is also used in {first}')
    for file, review in reviews.items():
        change, name = review["change_id"], run_name(review)
        if change not in key_files:
            problems.append(f'{file}, change_id: there is no answer key for "{change}"')
        # On a Mac, R1 and r1 give the same file name.
        first = run_files.setdefault(name.casefold(), file)
        if first != file:
            problems.append(f'{file}, run: the name "{name}" is already taken by {first}')
    return problems


def unique_fields(pairs):
    names = [name for name, _ in pairs]
    for name in names:
        if names.count(name) > 1:
            raise ValueError(f'"{name}" appears more than once in the same object')
    return dict(pairs)


def load_folder(folder, check_file):
    """Returns the content of every .json file by its path, and a list of problems."""
    contents, problems = {}, []
    for path in sorted(folder.glob("*.json")):
        try:
            content = json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
        except ValueError as error:
            problems.append(f"{path}: can't be read, {error}")
            continue
        if isinstance(content, dict):
            contents[path] = content
            problems += check_file(content, path)
        else:
            problems.append(f"{path}: must be an object")
    return contents, problems


def load_files(keys_folder, reviews_folder):
    """Returns the answer keys and the reviews by their paths, and a list of problems."""
    keys, problems = load_folder(keys_folder, check_key)
    if not keys and not problems:
        problems.append(f"{keys_folder}: there are no answer keys in this folder")
    reviews, review_problems = load_folder(reviews_folder, check_review)
    problems += review_problems
    # A typo in an answer key would also show up as a problem with its reviews.
    if not problems:
        problems = cross_check(keys, reviews)
    return keys, reviews, problems


def read_json(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        sys.exit(f"{path}: can't be read, {error}")


def check(keys_folder, reviews_folder):
    keys, reviews, problems = load_files(keys_folder, reviews_folder)
    if problems:
        print(*problems, sep="\n")
        return 1

    for path, review in reviews.items():
        if not review["finished"]:
            print(f"{path}: not finished, so it won't be graded")
    print(f"Answer keys: {len(keys)}, reviews: {len(reviews)}, no problems found")
    return 0
