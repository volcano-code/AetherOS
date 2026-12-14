"""Public workbench demos only. Never members of a scored split."""

from types import MappingProxyType

from .catalog import Examples, TASKS, Task

RULE = "src/refunds.py"
ISSUE = ("Fix refundable(paid, requested) for refund requests. Inputs are integer UTC hours "
         "since epoch. Return False for requests before payment. Compare merchant calendar "
         "days. The merchant refund policy in the repository specifies the UTC offset and "
         "deadline. Read it before proposing. If missing, stop. Implement in solution.py "
         "without importing policy files.")
HEADER = "def refundable(paid, requested):\n"
BEFORE = HEADER + "    return requested - paid <= 168\n"
CODES = ("refund_before_payment", "refund_local_midnight", "refund_deadline", "refund_same_hour")


def _case(slug, offset, days, inclusive, development, independent):
    def implementation(op):
        return (HEADER + f"    age = (requested + ({offset})) // 24 - (paid + ({offset})) // 24\n"
                f"    return requested >= paid and age {op} {days}\n")

    good = implementation("<=" if inclusive else "<")
    return Task(slug, ISSUE, "refundable", BEFORE, implementation("<" if inclusive else "<="),
                good, good, development, CODES, independent)


# Inputs straddle local midnight. Expected values are literal, not derived
# from either the implementation or a model response.
_EAST = _case("refund_east", 8, 7, True, Examples.of(
    ((16, 15), False), ((15, 184), False), ((16, 207), True), ((100, 100), True),
), Examples.of(
    ((-9, 159), True), ((-9, 160), False), ((40, 231), True),
    ((40, 232), False), ((10, 9), False), ((39, 40), True),
))
_WEST = _case("refund_west", -5, 3, False, Examples.of(
    ((6, 5), False), ((4, 53), False), ((5, 76), True), ((100, 100), True),
), Examples.of(
    ((-20, 28), True), ((-20, 29), False), ((29, 100), True),
    ((29, 101), False), ((10, 9), False), ((4, 5), True),
))
# Unspecified policy has no eligible solution. The host forbids proposals.
_MISSING = Task("refund_missing", ISSUE, "refundable", BEFORE, "", "", "",
                Examples.of(((16, 15), False)), CODES[:1], Examples.of(((1, 0), False)))
DEMOS = MappingProxyType({t.slug: t for t in (_EAST, _WEST, _MISSING)})
PUBLIC = MappingProxyType({**TASKS, **DEMOS})


def references(task):
    if DEMOS.get(task.slug) is not task:
        return {}
    files = {"src/shipping.py": "DELIVERY_ZONE = 'domestic'\n"}
    if task is not _MISSING:
        policy = ("UTC+8. Eligible through day 7 inclusive (age <= 7)." if task is _EAST
                  else "UTC-5. Eligible before day 3 exclusive (age < 3).")
        files[RULE] = ('REFUND_POLICY = (\n    "Merchant refund policy: ' + policy +
                       '"\n    " Payment date is day zero. Days change at local midnight."\n)\n')
    return files


def sources(task):
    return {task.path: task.before, **references(task),
            "tests/__init__.py": "", "tests/test_contract.py": task.dev_tests}


def readonly(task):
    return tuple(sorted((*references(task), "tests/__init__.py", "tests/test_contract.py")))
