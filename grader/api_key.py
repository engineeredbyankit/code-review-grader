import os
import re
import sys


def read_key(name):
    """Returns the key from an environment variable, or an empty text if it isn't set."""
    # A .env file from Windows can leave a line break at the end.
    key = os.environ.get(name, "").strip()
    # With a line break in the middle, Python's own error would show the whole key.
    if key and not re.fullmatch("[!-~]+", key):
        sys.exit(f"{name} has a space, a line break or another character that can't be in a key")
    return key


def without_key(text, key):
    """Makes one short line out of an error, without the key."""
    words = text.split()
    if key:
        # Some providers show the start and the end of a wrong key, so 5 characters of it are enough to hide a word.
        parts = [key[i:i + 5] for i in range(max(1, len(key) - 4))]
        words = ["***" if any(part in word for part in parts) else word for word in words]
    return " ".join(words)[:500]
