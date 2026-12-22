"""Verify the on-disk generation against an already approved, frozen batch."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

from aetheros.workspaces.files import MAX_TEXT_BYTES, _open_absolute_directory


_TURNS = {
    "stopped": 1,
    "invalid_selection": 1,
    "outside_edit_scope": 1,
    "invalid_edit": 2,
    "proposed": 2,
}


def _encoded(value):
    # Identical to pilot_batch.save. Even whitespace changes are detectable.
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def _check_file(directory, name, expected=None, *, expected_digest=None, limit=2 * MAX_TEXT_BYTES + 1024):
    before = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError("expected a regular batch file with one link")
    # The default limit covers one bounded text file's unified diff plus its hunk headers.
    if expected is not None:
        limit = len(expected)
    if not 0 < before.st_size <= limit:
        raise ValueError("unexpected batch file size")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(before, opened) or opened.st_nlink != 1:
            raise ValueError("batch file changed")
        raw = stream.read(limit + 1)
    if len(raw) != before.st_size or (
        raw != expected if expected is not None else sha256(raw).hexdigest() != expected_digest
    ):
        raise ValueError("batch file differs from frozen bytes")


def _verify_slot(directory, row):
    turns = row["turns"]
    status = row["status"]
    if (
        type(turns) is not list
        or _TURNS.get(status) != len(turns) - int("recovery_ms" in row)
        or (status == "proposed") != ("patch_sha256" in row)
    ):
        raise ValueError("incomplete batch slot")
    files = {"proposal.json": _encoded(row)}
    for i, turn in enumerate(turns, 1):
        marker = turn["prompt_sha256"]
        if not re.fullmatch("[a-f0-9]{64}", marker):
            raise ValueError("invalid attempt marker")
        files[f"turn-{i}.started"] = marker.encode()
        files[f"turn-{i}.json"] = _encoded(turn)
    names = set(files)
    if status == "proposed":
        names.add("fix.patch")
    if set(os.listdir(directory)) != names:
        raise ValueError("unexpected batch slot files")
    for name, expected in files.items():
        _check_file(directory, name, expected)
    if status == "proposed":
        _check_file(directory, "fix.patch", expected_digest=row["patch_sha256"])


def verify_files(folder: Path, frozen: dict) -> None:
    """Reject extra attempts, missing files, links and non-identical source receipts."""
    try:
        protocol, rows = frozen["protocol"], frozen["proposals"]
        names = [task["id"] for task in protocol["tasks"]]
        if (
            not names
            or names != [row["id"] for row in rows]
            or len(names) != len(set(names))
            or any(not re.fullmatch("[a-z0-9][a-z0-9_-]*", name) for name in names)
        ):
            raise ValueError("invalid batch slots")
        root = _open_absolute_directory(folder.absolute())
        try:
            if set(os.listdir(root)) != {"protocol.json", "frozen.json", *names}:
                raise ValueError("unexpected batch files")
            _check_file(root, "protocol.json", _encoded(protocol))
            _check_file(root, "frozen.json", _encoded(frozen))
            for row in rows:
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
                slot = os.open(row["id"], flags, dir_fd=root)
                try:
                    _verify_slot(slot, row)
                finally:
                    os.close(slot)
        finally:
            os.close(root)
    except (OSError, KeyError, TypeError) as exc:
        raise ValueError("invalid or incomplete batch files") from exc


def verify_export(folder: Path, report: dict) -> None:
    """Match every receipt and only the passing artifacts to a validated report."""
    from .pilot import TASKS

    try:
        frozen = report["frozen"]
        protocol = frozen["protocol"]["tasks"]
        proposals, results = frozen["proposals"], report["results"]
        ids = [task.slug for task in TASKS]
        if any([row["id"] for row in rows] != ids for rows in (protocol, proposals, results)):
            raise ValueError("unexpected export tasks")
        names = {"report.json", *(slug + ".json" for slug in ids)}
        names.update(row["id"] for row in results if row["status"] == "passed")
        root = _open_absolute_directory(folder.absolute())
        try:
            if set(os.listdir(root)) != names:
                raise ValueError("unexpected export files")
            _check_file(root, "report.json", _encoded(report))
            for task, spec, proposal, row in zip(TASKS, protocol, proposals, results, strict=True):
                _check_file(root, task.slug + ".json", _encoded(row))
                if row["status"] != "passed":
                    continue
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
                slot = os.open(task.slug, flags, dir_fd=root)
                try:
                    if set(os.listdir(slot)) != {"fix.patch", task.license_path}:
                        raise ValueError("unexpected export artifacts")
                    _check_file(slot, "fix.patch", expected_digest=proposal["patch_sha256"])
                    # The pinned GPL license alone is 35,149 bytes, larger than the patch cap.
                    _check_file(slot, task.license_path, expected_digest=spec["license_sha256"],
                                limit=64 * 1024)
                finally:
                    os.close(slot)
        finally:
            os.close(root)
    except (OSError, KeyError, TypeError) as exc:
        raise ValueError("invalid or incomplete export") from exc
