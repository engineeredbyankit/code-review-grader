import re
from pathlib import Path

PROJECT = Path(__file__).parent.parent


def test_part_of_the_report():
    """The README quotes the score and the known issues from the report of the example."""
    report = (PROJECT / "example/report/R1-report.md").read_text()
    score = re.search(r"\*\*Caught.*", report)[0]
    issues = re.search(r"## Known issues\n\n(.*?)\n\n## ", report, re.DOTALL)[1]
    quoted = "\n".join(f"> {line}".strip() for line in f"{score}\n\n{issues}".splitlines())
    assert quoted in (PROJECT / "README.md").read_text()
