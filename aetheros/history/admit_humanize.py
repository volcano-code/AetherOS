"""Two humanize regression contracts. All inputs below are synthetic."""

ISSUE = {
    "H1": "Formatting a list of zero elements raises instead of returning an empty string. "
          "Keep the normal joining of one, two and multiple elements, including falsey values.",
    "H2": "Rounding a file size near a unit boundary can display a full base of the smaller "
          "unit. Carry into the next available unit when the chosen precision requires it. "
          "Preserve sign and the decimal, binary and compact styles.",
}

NATIVE = {
    "H1": ("tests/test_lists.py::test_natural_list",),
    "H2": ("tests/test_filesize.py::test_naturalsize",),
}

DRIVER = {
    "H1": """
from humanize import natural_list

class EmptyList(list):
    pass

observations = []
for items in (EmptyList(), [0], [False], ["猫", 0], [None, "a", True], [1, 2, 3, 4]):
    try:
        observations.append(natural_list(items))
    except IndexError:
        observations.append({"exception": "IndexError"})
""",
    "H2": """
from humanize import naturalsize

observations = [
    naturalsize(999_960), naturalsize(999_930), naturalsize(-999_996, format="%.2f"),
    naturalsize(999_960, format="%.2f"), naturalsize(999_600, format="%.0f"),
    naturalsize(1024**2 - 12, binary=True), naturalsize(-(1024**2 - 30), gnu=True),
    naturalsize(1024**2 - 80, binary=True), naturalsize(10**33),
]
""",
}

EXPECTED = {
    "H1": ["", "0", "False", "猫 and 0", "None, a and True", "1, 2, 3 and 4"],
    "H2": ["1.0 MB", "999.9 kB", "-1.00 MB", "999.96 kB", "1 MB", "1.0 MiB",
           "-1.0M", "1023.9 KiB", "1000.0 QB"],
}

NOTE = {
    "H1": "仅在单项列表中错误地将 0 和 False 当成空值。",
    "H2": "按固定一位小数判断进位，忽略调用方指定的显示精度。",
}


def wrong(case: str, fixed: dict[str, bytes]) -> dict[str, bytes]:
    if case == "H1":
        path = "src/humanize/lists.py"
        old, new = b"return str(items[0])", b'return str(items[0] or "")'
    elif case == "H2":
        path = "src/humanize/filesize.py"
        old, new = b"float(format % (abs_bytes", b'float("%.1f" % (abs_bytes'
    else:
        raise ValueError("unknown humanize task")
    if fixed[path].count(old) != 1:
        raise ValueError("unexpected humanize revision")
    return {path: fixed[path].replace(old, new)}
