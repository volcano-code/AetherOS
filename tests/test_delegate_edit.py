"""Direct delegation is resolved statically. Fixtures are never executed."""

import json
from types import SimpleNamespace
import unittest

from aetheros.history import delegate_edit, function_search
from aetheros.history.snapshot import digest


TARGET = "src/image_ops.py"
MODULE = """from toolkit import IO

def compute(model, data, size):
    result = model.transform(data, width=size)
    return result

class Renderer:
    @classmethod
    def execute(cls, model, data, size):
        return IO.NodeOutput(compute(model, data, size))
"""
CALL = "compute(model, data, size)"
RESULT = "IO.NodeOutput(" + CALL + ")"


def setup(source, wrapper="Renderer.execute"):
    files = {TARGET: source.encode()}
    task = SimpleNamespace(files=files, target=TARGET, revision=digest(files[TARGET]),
                           issue="Preserve both dimensions")
    hits = function_search.search(files, task.revision, "compute execute", k=20)
    selected = next(c for c in hits if c["symbol"] == wrapper)
    return task, selected, hits


def resolve(source, wrapper="Renderer.execute"):
    return delegate_edit.delegated(*setup(source, wrapper))


class DelegateTests(unittest.TestCase):
    def test_method_result_wrapper_and_direct_module_delegation(self):
        self.assertEqual(resolve(MODULE)["symbol"], "compute")
        self.assertEqual(resolve(MODULE.replace(RESULT, CALL))["symbol"], "compute")
        plain = MODULE + "\ndef forward(model, data, size):\n    return compute(model, data, size=size)\n"
        self.assertEqual(resolve(plain, "forward")["symbol"], "compute")
        # Same-name arguments in unrelated scopes do not rebind the delegate.
        self.assertEqual(resolve(MODULE + "\ndef other(compute):\n    return compute\n")["symbol"], "compute")

    def test_rejects_truncated_wrapper_and_misbound_target(self):
        task, wrapper, hits = setup(MODULE + "        log(data)\n")
        partial = dict(wrapper, end=wrapper["end"]-1)
        excerpt = "\n".join(task.files[TARGET].decode().splitlines()[partial["start"]-1:partial["end"]])
        partial["sha256"] = digest(excerpt.encode())
        self.assertIsNone(delegate_edit.delegated(task, partial, hits))
        task, wrapper, hits = setup(MODULE)
        target = next(c for c in hits if c["symbol"] == "compute")
        for options in ([], [target, target], [dict(target, function_start=1)],
                        [dict(target, end=wrapper["end"])], [dict(target, path="src/other.py")]):
            with self.subTest(options=options):
                self.assertIsNone(delegate_edit.delegated(task, wrapper, options))
        with self.assertRaises(ValueError):
            delegate_edit.delegated(task, wrapper, [dict(target, sha256="b"*64)])

    def test_shadowed_name_duplicate_definition_and_dynamic_bindings(self):
        for more in ("compute = callback", "del compute", "from lib import fn as compute",
                     "from lib import *", "if flag:\n    compute = other",
                     "def compute():\n    return None", "class compute:\n    pass",
                     "def set_it():\n    global compute\n    compute = fn",
                     "globals()['compute'] = callback", "locals()['compute'] = callback",
                     "vars()['compute'] = callback", "exec(source)"):
            with self.subTest(more=more):
                self.assertIsNone(resolve(MODULE + "\n" + more + "\n"))
        for arg in ("compute", "IO"):
            with self.subTest(arg=arg):
                self.assertIsNone(resolve(MODULE.replace("cls, model", "cls, " + arg + ", model")))
        self.assertIsNone(resolve(MODULE.replace("def compute", "@rewrite\ndef compute")))
        self.assertIsNone(resolve(MODULE.replace("@classmethod", "@redirect")))
        self.assertIsNone(resolve(MODULE.replace("def execute(", "def execute[compute](")))
        self.assertIsNone(resolve(MODULE.replace("from toolkit import IO", "")))
        self.assertIsNone(resolve(MODULE.replace("from toolkit import IO", "IO = plugin()")))

    def test_arbitrary_nested_call_or_dynamic_receiver_is_not_a_delegate(self):
        for result in ("IO.NodeOutput(" + CALL + ", more())", "IO.NodeOutput(" + CALL + ", other=data)",
                       "IO.NodeOutput(compute(model, read(data), size))",
                       "factory().NodeOutput(" + CALL + ")", "IO.make(" + CALL + ")",
                       "IO.NodeOutput(" + CALL + " + other(data))",
                       "compute(*data)", "compute(model, **data)", "compute if data else None",
                       "self.compute(model, data, size)", "callback(" + CALL + ")",
                       "compute(model, data, size) if size else None",
                       "getattr(IO, 'compute')(model, data, size)"):
            with self.subTest(result=result):
                self.assertIsNone(resolve(MODULE.replace(RESULT, result)))

    def test_follow_uses_public_context_and_one_existing_variable(self):
        task, selected, matches = setup(MODULE)
        target = delegate_edit.delegated(task, selected, matches)
        row = dict(input="case", expected="square", actual="rectangle", passed=False)
        flow = delegate_edit.follow(task, target, dict(examples=[row], extra="hidden"))
        self.assertEqual(next(flow)["citation"], target)
        request = flow.send({"proof": []})
        self.assertNotIn("hidden", request["goal"])
        self.assertIn("insufficient", request["system"])
        answer = dict(line="4", keyword="height", value="size", failed_assumption="Wrong axis.")
        with self.assertRaises(StopIteration) as done:
            flow.send(dict(turn=dict(response=json.dumps(answer))))
        self.assertEqual(json.loads(done.exception.value)["replacement"],
                         "result = model.transform(data, height=size, width=size)")
        code = delegate_edit.agent.pair_agent.excerpt(task, target)
        for bad in (dict(line="2"), dict(keyword="width"), dict(value="data"),
                    dict(value="read()"), dict(line="", keyword="", value="")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                delegate_edit.insert_keyword(code, target, answer | bad)
