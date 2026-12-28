#!/usr/bin/env python3
"""Preview one atomic Python change on a pinned Git commit. No code execution or writes."""

import argparse
import json
from pathlib import Path
import re
from subprocess import SubprocessError
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.workbench import atomic_edit as editor  # noqa: E402
from aetheros.workbench.local_repository import Repository  # noqa: E402


def select(repo, targets):
    sites = {}
    for value in targets:
        m = re.fullmatch(r"([ABCD])=([^:]+):([1-9]\d{0,8})", value)
        editor.check(m and m[1] not in sites, "scope", "invalid_site")
        candidates = [c for c, *_ in repo.index if c["path"] == m[2] and c["start"] == int(m[3])]
        editor.check(len(candidates) == 1, "scope", "unknown_site")
        sites[m[1]] = candidates[0]
    return sites


def preview(args):
    editor.check("::" in args.repository, "scope", "pin_required")
    repo = Repository.open(args.repository)
    sites = select(repo, args.site)
    if args.list:
        sources = editor.sources(repo, sites)
        return (
            json.dumps(
                {k: dict(c, anchors=editor.anchors(sources[k])) for k, c in sites.items()}, indent=2
            )
            + "\n"
        )
    path = args.edits or args.patch
    editor.check(path.is_file() and not path.is_symlink(), "scope", "invalid_input")
    with path.open("rb") as stream:
        raw = stream.read(131073)
    editor.check(0 < len(raw) <= 131072, "scope", "input_size")
    if args.edits:
        result = editor.render(repo, sites, parse_protocol_json(raw))
    else:
        result = editor.from_diff(repo, sites, raw.decode("utf-8"))
    editor.check(editor.from_diff(repo, sites, result[2]) == result, "scope", "roundtrip")
    return result[2]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("repository", metavar="REPOSITORY::COMMIT")
    parser.add_argument("--site", action="append", required=True, metavar="A=PATH:DEF_LINE")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--list", action="store_true", help="show statement anchors relative to each function"
    )
    mode.add_argument("--edits", type=Path, help="JSON array of edits")
    mode.add_argument("--patch", type=Path, help="plain unified diff")
    args = parser.parse_args(argv)
    try:
        result = preview(args)
    except editor.EditError as exc:
        print(json.dumps(dict(layer=exc.layer, error=exc.code)), file=sys.stderr)
        return 2
    except (
        OSError,
        SubprocessError,
        ValueError,
        TypeError,
        OverflowError,
        RecursionError,
        SyntaxError,
    ):
        print('{"layer":"input","error":"invalid_input"}', file=sys.stderr)
        return 2
    sys.stdout.write(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
