"""Container driver for sealed fixture QA.

Both interpreter command lines stay free of user data. The child receives
the script and observations via anonymous files. The independent answer key
never crosses the host boundary, and the development suite uses a digest.
"""

from .catalog import Task, _sha


_WORKER = r"""
import json
import sys

result_fd = int(sys.argv.pop())
with open(int(sys.argv.pop()), "rb") as request:
    function, inputs = json.load(request)
sys.path.insert(0, "/workspace")
import solution

values = []
for args in inputs:
    try:
        value = getattr(solution, function)(*args)
    except ValueError:
        if function != "ordered":
            raise
        value = {"error": "ValueError"}
    else:
        if function == "ordered" and type(value) is not list:
            raise TypeError("expected list of ids")
    values.append(value)
with open(result_fd, "w", encoding="utf-8") as results:
    json.dump(values, results, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
"""


_DRIVER = r"""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


class Contract(unittest.TestCase):
    def test_observations(self):
        inputs = json.loads(INPUTS)
        with (tempfile.TemporaryFile() as script, tempfile.TemporaryFile() as request,
              tempfile.TemporaryFile() as result):
            script.write(WORKER.encode())
            script.seek(0)
            request.write(encode([FUNCTION, inputs]).encode())
            request.seek(0)
            request_fd, result_fd = request.fileno(), result.fileno()
            with subprocess.Popen(
                [sys.executable, "-I", "-B", "-", str(request_fd), str(result_fd)],
                stdin=script, stdout=subprocess.PIPE, pass_fds=(request_fd, result_fd),
            ) as child:
                if child.stdout.read(1):
                    child.kill()
                    self.fail("unexpected candidate output")
                self.assertEqual(child.wait(), 0)
            result.seek(0)
            raw = result.read(16385)
            self.assertLessEqual(len(raw), 16384)
        values = json.loads(raw.decode("utf-8"))
        self.assertIs(type(values), list)
        self.assertGreater(len(values), 0)
        self.assertEqual(len(values), len(inputs))
        self.assertEqual(raw, encode(values).encode())
        print(encode({"case": CASE, "values": values}), flush=True)
        if EXPECTED_SHA256 is not None:
            self.assertEqual(hashlib.sha256(raw).hexdigest(), EXPECTED_SHA256)
"""


def private_driver(task: Task, suite: str) -> str:
    if suite == "development":
        examples = task.development
        digest = _sha("[" + ",".join(examples.outcomes) + "]")
    elif suite == "independent":
        examples = task.independent
        digest = None
    else:
        raise ValueError("invalid private QA suite")
    case = f"{task.slug}:{suite}:1"
    return (
        f"WORKER = {_WORKER!r}\nFUNCTION = {task.function!r}\nINPUTS = {examples.inputs!r}\n"
        f"CASE = {case!r}\nEXPECTED_SHA256 = {digest!r}\n" + _DRIVER
    )
