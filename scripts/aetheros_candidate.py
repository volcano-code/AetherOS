#!/usr/bin/env python3
"""Build a deterministic replay candidate from a clean committed checkout and an explicit list."""

import argparse
from base64 import b64encode
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aetheros.history.admission import require  # noqa: E402

BASE = ROOT / "docs/evidence/r4-26"
STATIC = ROOT / "aetheros/approvals/static"
spec = spec_from_file_location("rc_replay", BASE / "replay.py")
replay = module_from_spec(spec)
spec.loader.exec_module(replay)
NAME = "AetherOS-" + replay.VERSION + ".zip"


def encode(value):
    return (
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode()


def _csp(text):
    return "'sha256-" + b64encode(sha256(text.encode()).digest()).decode() + "'"


def html(data):
    css = (
        (STATIC / "evidence.css").read_text(encoding="utf-8")
        + """
body {margin:0; color:#132b34; background:#f7f9f9; font:15px system-ui,sans-serif}
header {background:#fff; border-bottom:1px solid #dce6e5}
header>div,main {margin:auto; max-width:1160px; padding:0 clamp(15px,4vw,52px)}
header>div {height:74px; display:flex; align-items:center; gap:15px}
header svg {width:36px; height:36px}
header b {font-size:21px; letter-spacing:-.05em}
header small {font:600 12px ui-monospace,monospace; margin-left:auto; color:#166052}
header span {border-left:1px solid #ccd8d7; padding-left:17px; color:#4c606b}
main {margin-top:25px; margin-bottom:38px}
@media(max-width:580px){header span{display:none}header>div{height:62px;gap:10px}main{margin-top:16px}}
"""
    )
    module = (STATIC / "evidence.js").read_text(encoding="utf-8")
    require(module.count("export function mountEvidence") == 1, "renderer changed")
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).replace(
        "<", "\\u003c"
    )
    js = module.replace("export function mountEvidence", "function mountEvidence")
    js += '\nmountEvidence(document.querySelector("main"),' + raw + ");\n"
    require(
        "</script" not in js.lower() and "</style" not in css.lower(), "unexpected embedded content"
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src {_csp(js)}; style-src {_csp(css)}; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AetherOS · 代码修复回放</title><style>{css}</style></head>
<body><header><div><svg aria-hidden="true" viewBox="0 0 36 36">
<rect width="36" height="36" rx="9" fill="#123b3b"/>
<path d="M7 26 17 8h3l9 18h-5L18.4 14 12 26Z" fill="#a2f4d5"/>
<path d="M16 22h6v4h-6z" fill="#fff"/></svg><b>AetherOS</b>
<span>代码修复回放</span><small>OFFLINE　{replay.VERSION}</small></div></header>
<main><noscript>请启用本地 JavaScript，或使用 replay.py 在终端核对归档。</noscript></main>
<script>{js}</script></body></html>""".encode()


def manifest(source, files):
    return dict(
        version=replay.VERSION,
        source=source,
        runtime="Python 3.12 / 3.13, stdlib",
        mode="recorded decisions and arithmetic only",
        sha256={k: sha256(v).hexdigest() for k, v in files.items()},
    )


def assets(data):
    result = {"index.html": html(data), "evidence.json": encode(data)}
    paths = {
        "LICENSE": ROOT / "LICENSE",
        "HUMANIZE-LICENSE.txt": BASE.parent / "r4-23/deliveries/H1-LICENSE.txt",
        "README.md": BASE / "START.md",
    }
    for name in replay.ASSETS:
        if name not in result:
            path = paths.get(name, BASE / name)
            require(
                path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT),
                "missing asset",
            )
            result[name] = path.read_bytes()
    return result


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()


def check_archive(path, *, expected_files=None, expected_source=None):
    """Compare the payload to this checkout, independently of the enclosed manifest."""
    if expected_files is None:
        from aetheros.history.closeout import collect

        expected_files = assets(collect())
    with ZipFile(path) as archive:
        require(
            sorted(archive.namelist()) == sorted([*replay.ASSETS, "manifest.json"])
            and sum(i.file_size for i in archive.infolist()) <= 4 * 1024**2
            and all(
                i.create_system == 3
                and (i.external_attr >> 16) == 0o100644
                and i.compress_type == ZIP_DEFLATED
                and not i.flag_bits & 1
                for i in archive.infolist()
            ),
            "unexpected archive",
        )
        body = archive.read("manifest.json")
        info = json.loads(body)
        files = {name: archive.read(name) for name in replay.ASSETS}
    replay.integrity(info, files)
    source = info["source"] if expected_source is None else expected_source
    require(
        body == encode(manifest(source, expected_files)) and files == expected_files,
        "archive differs from expected source",
    )
    data = json.loads(files["evidence.json"])
    return dict(source=info["source"], **replay.recount(data))


def media_checksums():
    media = {
        "demo": "DEMO.mp4",
        "captions": "DEMO.zh.vtt",
        "application": "APPLICATION.pdf",
        "agent": "AGENT.pdf",
    }
    checksums = {}
    for key, name in media.items():
        path = BASE / name
        require(path.is_file() and not path.is_symlink(), "missing regular file")
        checksums[key + "_sha256"] = sha256(path.read_bytes()).hexdigest()
    return checksums


def build(folder):
    from aetheros.history.closeout import collect

    require(not git("status", "--porcelain"), "use a clean committed checkout")
    source = git("rev-parse", "HEAD")
    path = folder / NAME
    checksum = folder / (NAME + ".sha256")
    receipt = folder / (NAME + ".json")
    require(
        not folder.is_symlink()
        and all(not f.exists() and not f.is_symlink() for f in (path, checksum, receipt)),
        "use a fresh output directory",
    )
    media = media_checksums()
    data = collect()
    replay.recount(data)
    files = assets(data)
    info = manifest(source, files)
    replay.integrity(info, files)
    payload = dict(files, **{"manifest.json": encode(info)})
    folder.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for name, body in sorted(payload.items()):
            item = ZipInfo(name, (2026, 12, 27, 0, 0, 0))
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            archive.writestr(item, body, compress_type=ZIP_DEFLATED, compresslevel=9)
    result = check_archive(path, expected_files=files, expected_source=source)
    digest = sha256(path.read_bytes()).hexdigest()
    with checksum.open("x", encoding="ascii", newline="\n") as output:
        output.write(f"{digest}  {NAME}\n")
    with receipt.open("xb") as output:
        output.write(
            encode(
                dict(
                    source=source,
                    version=replay.VERSION,
                    archive=NAME,
                    bytes=path.stat().st_size,
                    sha256=digest,
                    **media,
                )
            )
        )
    return dict(sha256=digest, **result)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    args = cli.parse_args()
    print(json.dumps(check_archive(args.check) if args.check else build(args.out)))
