"""Closed, versioned vocabulary shared by the read-only peer and its host."""

import json

SERVER_INFO = {"name": "aetheros-retrieval", "version": "1.0.0"}
PROTOCOL = "2025-11-25"
MAX_FRAME = 32768
MAX_RESULT = 12288
MAX_CALLS = 16


def _schema(name, description, **fields):
    props = {"revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"}, **fields}
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "additionalProperties": False, "required": list(props), "properties": props,
    }}


TOOLS = [
    _schema("search", "Find Python reference statements in the pinned snapshot.",
            query={"type": "string", "minLength": 1, "maxLength": 512},
            strategy={"type": "string", "enum": ["path", "symbol", "lexical"]},
            k={"type": "integer", "minimum": 1, "maximum": 5}),
    _schema("read", "Read one inclusive line range in a pinned reference file.",
            path={"type": "string", "pattern": r"^src/[A-Za-z][A-Za-z0-9_]{0,63}\.py$"},
            start={"type": "integer", "minimum": 1}, end={"type": "integer", "minimum": 1}),
]


def pack(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate field")
    return value


def _invalid(_):
    raise ValueError("unexpected numeric value")


def unpack(data: bytes) -> dict:
    if len(data) > MAX_FRAME:
        raise ValueError("frame too large")
    value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique,
                       parse_float=_invalid, parse_constant=_invalid)
    if type(value) is not dict:
        raise ValueError("object required")
    return value


def invoke(index, name, arguments):
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if (not tool or type(arguments) is not dict
            or set(arguments) != set(tool["inputSchema"]["required"])
            or arguments["revision"] != index.revision):
        raise ValueError("unadmitted call")
    if name == "search":
        hits = index.search(arguments["query"], arguments["strategy"], arguments["k"])
    else:
        hits = [index.read(arguments["path"], arguments["start"], arguments["end"])]
    result = {"citations": hits}
    if len(pack(result)) > MAX_RESULT:
        raise ValueError("result too large")
    return result
