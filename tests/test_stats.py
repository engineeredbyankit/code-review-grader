import pytest

from grader.stats import kappa, wilson_range

YES, NO = ("yes", "yes"), ("no", "no")
GENEROUS, STRICT = ("yes", "no"), ("no", "yes")


@pytest.mark.parametrize("caught, total, expected", [
    (0, 15, "0% to 20%"),
    (8, 15, "30% to 75%"),
    (15, 15, "80% to 100%"),
    (1, 1, "21% to 100%"),
])
def test_wilson_range(caught, total, expected):
    low, high = wilson_range(caught, total)
    assert f"{low:.0%} to {high:.0%}" == expected


def test_exact_ends():
    for total in range(1, 101):
        assert wilson_range(0, total)[0] == 0
        assert wilson_range(total, total)[1] == 1


@pytest.mark.parametrize("pairs, expected", [
    ([YES] * 10 + [NO] * 33 + [GENEROUS, STRICT], 0.88),
    ([STRICT] * 10 + [NO] * 90, 0),
    ([YES, NO], 1),
    ([GENEROUS, STRICT], -1),
    ([NO] * 45, None),
    ([YES] * 45, None),
    ([], None),
])
def test_kappa(pairs, expected):
    assert kappa(pairs) == pytest.approx(expected, abs=0.005)
