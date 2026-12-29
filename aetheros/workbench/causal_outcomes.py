"""Project public example verdicts by position without copying any payloads."""

from aetheros.history.admission import require


def witnesses(row):
    """Compare a single fully executed candidate to its original parent."""
    count = len(row["observed"])
    require(row["executed"] is True and 0 < count <= 8, "incomplete public examples")
    feedback = row["feedback"]

    def positions(field):
        items = feedback[field]
        require(
            type(items) is list
            and all(type(i) is int and 0 <= i < count for i in items)
            and len(items) == len(set(items)),
            "invalid example indices",
        )
        return set(items)

    failed = positions("failed")
    fixed = positions("repaired")
    broken = positions("regressed")
    require(
        not failed & fixed and broken <= failed and (failed - broken or fixed),
        "inconsistent example changes",
    )
    return [
        "broken" if i in broken else "still" if i in failed else "fixed" if i in fixed else "stable"
        for i in range(count)
    ]
