"""The fixed stdio service exposes just one snapshot, with no arbitrary host paths."""

from io import BytesIO
import json
import unittest

from scripts.ci import retrieval_server as server
from aetheros.retrieval.index import Index
from aetheros.retrieval.protocol import invoke, unpack


def message(method, params=None, identifier=1):
    result = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if identifier is not None:
        result["id"] = identifier
    return result


HELLO = message("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                               "clientInfo": {"name": "local", "version": "1"}})
READY = message("notifications/initialized", identifier=None)
LIST = message("tools/list", identifier=2)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.index = Index({"src/solution.py": "pass", "src/data.py": "FLAG = 'ignored'"}, "src/solution.py")
        self.args = {"revision": self.index.revision, "query": "FLAG", "strategy": "symbol", "k": 1}

    def send(self, *rows):
        out = BytesIO()
        server.serve(self.index, BytesIO(b"".join(json.dumps(r).encode() + b"\n" for r in rows)), out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_full_handshake_and_same_revision_for_both_tools(self):
        read = dict(revision=self.index.revision, path="src/data.py", start=1, end=1)
        rows = self.send(HELLO, READY, LIST,
                         message("tools/call", {"name": "search", "arguments": self.args}, 3),
                         message("tools/call", {"name": "read", "arguments": read}, 4))
        self.assertEqual([r["id"] for r in rows], [1, 2, 3, 4])
        self.assertEqual(rows[0]["result"]["capabilities"], {"tools": {}})
        self.assertEqual([t["name"] for t in rows[1]["result"]["tools"]], ["search", "read"])
        self.assertEqual(rows[2]["result"], rows[3]["result"])
        result = json.loads(rows[-1]["result"]["content"][0]["text"])
        self.assertEqual(result["citations"][0]["text"], "FLAG = 'ignored'")

    def test_unexpected_routes_and_out_of_order_calls_terminate(self):
        for rows in [(LIST,), (HELLO, LIST), (HELLO, READY, LIST, LIST),
                     (HELLO, READY, LIST, message("tools/list_changed", identifier=4)),
                     (HELLO, READY, LIST, message("sampling/createMessage", identifier=3)),
                     (HELLO, READY, LIST, message("tools/call", {"name": "write"}, 3)),
                     (HELLO, READY, LIST, message("tools/call", {"name": "search", "arguments": self.args}, 2))]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.send(*rows)

    def test_no_implicit_arguments_or_revision_refresh(self):
        for fields in ({"revision": "0" * 64}, {"query": ""}, {"owner_id": "me"}, {"k": True},
                       {"k": 6}, {"strategy": "hybrid"}, {"path": "src/data.py"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                invoke(self.index, "search", {**self.args, **fields})
        for path in ("../README.md", "src/solution.py", "src/missing.py"):
            with self.assertRaises(ValueError):
                invoke(self.index, "read", dict(path=path, start=1, end=1, revision=self.index.revision))

    def test_duplicate_keys_oversize_and_non_finite_values_are_rejected(self):
        for data in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e999}', b'{}' + b' ' * 32768):
            with self.assertRaises(ValueError):
                unpack(data)
