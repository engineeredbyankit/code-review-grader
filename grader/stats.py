from math import sqrt

# 95% of a normal distribution lies within 1.96 standard deviations of its middle.
Z = 1.96


def wilson_range(caught, total):
    share = caught / total
    middle = share + Z**2 / (2 * total)
    spread = Z * sqrt(share * (1 - share) / total + Z**2 / (4 * total**2))
    scale = 1 + Z**2 / total
    # Rounding can put these two ends slightly off, and then 0% would show up as -0%.
    low = 0.0 if caught == 0 else (middle - spread) / scale
    high = 1.0 if caught == total else (middle + spread) / scale
    return low, high


def kappa(pairs):
    """Cohen's kappa for pairs of "yes" and "no". 1 means they always match, 0 means no more often than by luck."""
    total = len(pairs)
    matches = sum(judge == person for judge, person in pairs)
    judge_yes = sum(judge == "yes" for judge, _ in pairs)
    person_yes = sum(person == "yes" for _, person in pairs)
    # What luck alone would match, times the total, so that it stays a whole number.
    luck = judge_yes * person_yes + (total - judge_yes) * (total - person_yes)
    # When both only ever say the same thing, luck matches everything and there's nothing left to divide by.
    if luck == total**2:
        return None
    return (total * matches - luck) / (total**2 - luck)
