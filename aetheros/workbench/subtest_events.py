"""Supplemental pytest subtest adapter. No changes to any frozen launcher."""

from hashlib import sha256
import json


def _typed(value):
    kind = type(value)
    if kind is dict:
        if not all(type(k) is str for k in value):
            raise ValueError("non-string subtest parameter")
        return ["dict", [[k, _typed(value[k])] for k in sorted(value)]]
    if kind in (tuple, list):
        return [kind.__name__, [_typed(x) for x in value]]
    if value is None or kind in (str, int, float, bool):
        return [kind.__name__, value]
    raise TypeError("unsupported subtest value")


def _label(context):
    raw = json.dumps(_typed((context.msg, context.kwargs)), separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def adapt(base):
    """Keep ordinary item accounting; add the identity of each explicit subtest."""

    class WithSubtests(base):
        def pytest_runtest_logreport(self, report):
            cls = type(report)
            if (
                report.when != "call"
                or report.skipped
                or (cls.__module__, cls.__name__) != ("_pytest.subtests", "SubtestReport")
            ):
                return super().pytest_runtest_logreport(report)
            item = report.nodeid
            if item not in self.items or "[subcase-" in item:
                raise ValueError("uncollected parent")
            child = item + "[subcase-" + _label(report.context) + "]"
            # Identical contexts remain duplicates. The original receipt check
            # rejects them instead of treating repeated calls as extra coverage.
            self.items.append(child)
            self.calls.append([child, report.outcome])

    return WithSubtests
