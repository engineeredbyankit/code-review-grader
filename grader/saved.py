import json
import re
from datetime import date
from hashlib import sha256

from grader.files import read_json, run_name
from grader.question import VERSION, text_fingerprint
from grader.scoring import on_listed_place


def file_fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def finished_runs(keys, reviews):
    """Returns every finished run with its answer key, and with the fields that both of its files start with."""
    key_paths = {key["change_id"]: path for path, key in keys.items()}
    runs = []
    for review_path, review in reviews.items():
        if not review["finished"]:
            continue
        key_path = key_paths[review["change_id"]]
        key = keys[key_path]
        runs.append({
            "name": run_name(review),
            "key": key,
            "review": review,
            "issues": {issue["id"]: issue for issue in key["issues"]},
            "comments": {comment["id"]: comment for comment in review["comments"]},
            "fields": {
                "change_id": review["change_id"],
                "reviewer": review["reviewer"],
                "run": review["run"],
                "answer_key_fingerprint": file_fingerprint(key_path),
                "review_fingerprint": file_fingerprint(review_path),
            },
        })
    return runs


def new_answers(run, judge):
    return run["fields"] | {
        "judge": {
            "model": judge.model,
            "settings": judge.settings,
            "instructions_version": VERSION,
            "instructions_fingerprint": text_fingerprint(),
        },
        "answered_by": None,
        "date": date.today().isoformat(),
        "refused": 0,
        "questions": [
            {
                "issue": issue["id"],
                "comment": comment["id"],
                "on_listed_place": on_listed_place(comment, issue),
                "answers": [],
            }
            for issue in run["key"]["issues"]
            for comment in run["review"]["comments"]
        ],
    }


def new_labels(run):
    return run["fields"] | {
        "practice": False,
        "questions": [
            {"issue": issue["id"], "comment": comment["id"], "label": None, "old_labels": []}
            for issue in run["key"]["issues"]
            for comment in run["review"]["comments"]
        ],
        "comments": [
            {"comment": comment["id"], "label": None, "old_labels": []} for comment in run["review"]["comments"]
        ],
    }


def load_saved(run, folder, kind):
    """Returns the path of the run's answers or labels, what's saved there or None, and a list of problems."""
    path = folder / f"{run['name']}-{kind}.json"
    if not path.exists():
        return path, None, []
    saved = read_json(path)
    parts = {"answer_key_fingerprint": "the answer key", "review_fingerprint": "the review"}
    changed = [part for field, part in parts.items() if saved[field] != run["fields"][field]]
    return path, saved, [f"{path}: {part} has changed since the first {kind} were saved" for part in changed]


def missing(question):
    return 3 - len(question["answers"])


def get_answers(saved):
    """Returns the judge's answers to every question that has all 3 of them, so none if there's no file yet."""
    if not saved:
        return {}
    return {(item["issue"], item["comment"]): item["answers"] for item in saved["questions"] if not missing(item)}


def get_labels(saved):
    if not saved:
        return {}
    return {(item["issue"], item["comment"]): item["label"] for item in saved["questions"] if item["label"]}


def same_model(asked, name):
    """A provider can add a date to the name that was asked for, like -2026-04-23 or -20251001."""
    return re.fullmatch(re.escape(asked) + r"(-\d{4}-?\d\d-?\d\d)?", name)


def save(path, content):
    # The old file stays complete until the new one is, even if this gets stopped halfway.
    part = path.with_suffix(".part")
    part.write_text(json.dumps(content, indent=2))
    part.replace(path)
