"""Fresh, pinned AutoResearchClaw regressions for the supplemental cohort.

The drivers import the historical files normally inside the networkless test
container. Fixtures supply only missing dependencies and local I/O controls.
"""

from .holdout_v4 import CLAW
from .repository import Revision
from .ten_support import HistoryCase


TITLE = """
from researchclaw.templates.converter import _parse_sections, _extract_title

def call(x):
    return _extract_title(_parse_sections(x), x)
"""

TITLES = {
    "public": [
        ("## Title\n**Learning to Count**\nA note", "Learning to Count"),
        ("## Title Efficient Search\n## Abstract", "Efficient Search"),
        ("# A Working Paper", "A Working Paper"),
    ],
    "regression": [
        ("# Title\n**Old Format**\nMore", "Old Format"),
        ("# Abstract\nOverview\n## A Study in Charts", "A Study in Charts"),
        ("# Title Repeated Trials\n# Discussion", "Repeated Trials"),
        ("# Overview\n## title\nHighlights", "Highlights"),
        ("", "Untitled Paper"),
    ],
    "independent": [
        ("## TITLE\nCafé & 数据\nSubheading", "Café & 数据"),
        ("Summary\n## Title   Three Approaches\nNotes", "Three Approaches"),
        ("## References\n## Abstract\n## Reading Time", "Reading Time"),
        ("### Title\nIgnore this\n# Main Heading", "Main Heading"),
        ("## Title\n\n## Appendix\n## Primary Study", "Primary Study"),
        ("First plain line\nAnother", "First plain line"),
        ("# Abstract\nText\n# Title\nFirst Line\nSecond Line", "First Line"),
    ],
}


# A platform resolver and version probe, both in memory. No commands are run.
LAUNCHER = """
from types import SimpleNamespace
from unittest.mock import patch
from researchclaw import cli

def call(x):
    resolved, code = x["resolved"], x["exit"]
    def which(name):
        return resolved if name == "opencode" else None
    def run(command, **kwargs):
        if command != [resolved, "--version"] or resolved is None:
            raise FileNotFoundError
        if code == "timeout":
            raise TimeoutError
        return SimpleNamespace(returncode=code)
    with patch.object(cli, "shutil", SimpleNamespace(which=which)), patch.object(
        cli, "subprocess", SimpleNamespace(run=run)
    ):
        return cli._is_opencode_installed()
"""


def _probes(*rows):
    return [({"resolved": name, "exit": code}, expected) for name, code, expected in rows]


LAUNCHERS = {
    "public": _probes(
        ("tools/opencode.cmd", 0, True),
        ("opencode", 0, True),
        (None, 0, False),
    ),
    "regression": _probes(
        ("bin/opencode.exe", 0, True),
        ("App Tools/opencode.cmd", 1, False),
        ("opencode", 2, False),
        ("cli/opencode", 0, True),
        ("dev/opencode.exe", "timeout", False),
    ),
    "independent": _probes(
        ("Tools V2/nested/opencode.cmd", 0, True),
        ("测试工具/opencode.exe", 0, True),
        ("OPENCODE.CMD", 0, True),
        ("tool/opencode", 127, False),
        ("opencode", "timeout", False),
        ("old/launcher.bat", 0, True),
        ("tools/opencode.cmd", 7, False),
    ),
}


# Exercise real temporary files. Interrupt writes deterministically. Record an
# attempted second release without passing an invalid descriptor to close().
CHECKPOINT = """
from contextlib import contextmanager
from enum import IntEnum
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory, mkstemp
from types import SimpleNamespace
from unittest.mock import patch
from researchclaw.pipeline import runner

def call(x):
    stage = IntEnum("Stage", {"STEP": x["stage"]}).STEP
    label, fault = x["run"], x["fault"]
    descriptors = []
    duplicates = []
    def acquire(*args, **kwargs):
        fd, name = mkstemp(*args, **kwargs)
        descriptors.append(fd)
        return fd, name
    def released(fd):
        try:
            os.fstat(fd)
        except OSError:
            return True
        return False
    def close(fd):
        if released(fd):
            duplicates.append(fd)
            raise OSError("already released")
        os.close(fd)
    @contextmanager
    def writer(*args, **kwargs):
        if fault == "open":
            raise OSError("open")
        with open(*args, **kwargs) as stream:
            def write(text):
                if fault in ("write", "partial"):
                    if fault == "partial":
                        stream.write(text[:5])
                    raise OSError("write")
                return stream.write(text)
            yield SimpleNamespace(write=write)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        target = folder / "checkpoint.json"
        if fault == "replace":
            target.mkdir()
        elif x["prior"]:
            target.write_text("prior", encoding="utf-8")
        status = "saved"
        with patch.object(runner, "os", SimpleNamespace(close=close)), patch.object(
            runner, "tempfile", SimpleNamespace(mkstemp=acquire)
        ), patch.object(runner, "open", writer, create=True):
            try:
                runner._write_checkpoint(folder, stage, label)
            except IsADirectoryError:
                status = "replace"
            except OSError as exc:
                status = str(exc)
        assert descriptors and all(released(fd) for fd in descriptors)
        assert set(folder.iterdir()) <= {target}
        if fault == "none":
            record = json.loads(target.read_text(encoding="utf-8"))
            assert (record["run_id"], record["last_completed_stage"], record["last_completed_name"]) == (
                label, int(stage), stage.name)
        elif fault == "replace":
            assert target.is_dir()
        elif x["prior"]:
            assert target.read_text(encoding="utf-8") == "prior"
        else:
            assert not target.exists()
        return {"result": status, "double_close": bool(duplicates)}
"""

CHECKPOINT_STUBS = {
    "src/researchclaw/__init__.py": b"",
    "src/researchclaw/pipeline/__init__.py": b"",
    "src/researchclaw/adapters.py": b"AdapterBundle = object\n",
    "src/researchclaw/config.py": b"RCConfig = object\n",
    "src/researchclaw/evolution.py": b"EvolutionStore = extract_lessons = object\n",
    "src/researchclaw/knowledge/__init__.py": b"",
    "src/researchclaw/knowledge/base.py": b"write_stage_to_kb = None\n",
    "src/researchclaw/pipeline/executor.py": b"StageResult = execute_stage = object\n",
    "src/researchclaw/pipeline/stages.py": (
        b"DECISION_ROLLBACK = MAX_DECISION_PIVOTS = NONCRITICAL_STAGES = STAGE_SEQUENCE = ()\n"
        b"class Stage:\n    TOPIC_INIT = 1\n"
        b"StageStatus = object\n"),
}


def _save(stage, name, fault, prior, status):
    return ({"stage": stage, "run": name, "fault": fault, "prior": prior},
            {"result": status, "double_close": False})


CHECKPOINTS = {
    "public": [
        _save(1, "pilot", "write", False, "write"),
        _save(2, "repeat", "none", True, "saved"),
        _save(3, "demo", "replace", False, "replace"),
    ],
    "regression": [
        _save(4, "draft", "none", False, "saved"),
        _save(5, "fifth", "partial", False, "write"),
        _save(6, "early", "open", False, "open"),
        _save(7, "笔记", "write", True, "write"),
        _save(8, "sync", "replace", False, "replace"),
    ],
    "independent": [
        _save(9, "resume", "partial", True, "write"),
        _save(10, "", "none", True, "saved"),
        _save(11, "rewrite", "open", True, "open"),
        _save(12, "démo", "none", False, "saved"),
        _save(13, "x" * 180, "write", False, "write"),
        _save(14, "next", "replace", False, "replace"),
    ],
}


def cohort():
    return (
        HistoryCase(
            "U08", None,
            Revision("75da2a03d36192b5d74f9bcef4e714b3c6d07c36", "6277be044f249973a125ea57ee00ae4a3526f0ab"),
            Revision("67942487844b983a349216cbcc1536f448a8dbd9", "8d31022879f88d7e5794e4d95846e28abb8a4e1f"),
            "Markdown conversion often picks a placeholder as the paper title. Recognize first- and "
            "second-level title sections with text on the first body line or in the same heading "
            "after the word Title. Otherwise use the first suitable heading at either level. Preserve "
            "bold removal in the title body and the existing plain-text and empty-document fallbacks.",
            "src/researchclaw/templates/converter.py",
            ("researchclaw/templates/conference.py", "researchclaw/templates/compiler.py",
             "researchclaw/report.py", "researchclaw/writing_guide.py"),
            None, CLAW, "_extract_title", TITLE,
            {"src/researchclaw/__init__.py": b"", "src/researchclaw/templates/__init__.py": b"",
             "src/researchclaw/templates/conference.py": b"ConferenceTemplate = object\n"}, TITLES,
            license_file="pyproject.toml",
            license_digest="4fe492a81fb9415140ee8cb8e5d0905e58946c5fa1caca1c57b899b66898dff3",
        ),
        HistoryCase(
            "U09", None,
            Revision("fd68910c9b13ae2a9646c173fe873a64b53bc700", "10e5d47859b3fdeca96f7d6d4851e76d9ada3dbe"),
            Revision("07de41996d77a512380e45cdcb933fc515330d29", "0d60bf3758f40bf76f071b3d888581f987b956b9"),
            "The command line reports that OpenCode is absent even when the platform finds a working "
            "launcher with an extension or directory. Respect the resolved launcher when verifying its "
            "version. Missing commands, timeouts and nonzero exits must still report unavailable.",
            "src/researchclaw/cli.py",
            ("researchclaw/health.py", "researchclaw/hardware.py",
             "researchclaw/pipeline/opencode_bridge.py", "researchclaw/llm/anthropic_adapter.py"),
            None, CLAW, "_is_opencode_installed", LAUNCHER,
            {"src/researchclaw/__init__.py": b"", "src/researchclaw/adapters.py": b"AdapterBundle = object\n",
             "src/researchclaw/config.py": b"CONFIG_SEARCH_ORDER = EXAMPLE_CONFIG = RCConfig = resolve_config_path = None\n",
             "src/researchclaw/health.py": b"print_doctor_report = run_doctor = write_doctor_report = None\n"},
            LAUNCHERS,
        ),
        HistoryCase(
            "U10", None,
            Revision("25931b7085afd43ac6c99c6a3bb687371cdd9909", "5087358642fbaa75ba8e5eb29ebc34910afa1a93"),
            Revision("5b66459c450b40e1af7b0cc75345db18b8256a6a", "cd7bba8d6079738b5379a00382ee1de0cae91703"),
            "An interrupted pipeline checkpoint may close a temporary descriptor twice. Release each "
            "file handle exactly once, remove abandoned temporary files, leave the previous checkpoint "
            "intact and preserve the original error. Successful saves should still commit the current "
            "stage and run identifier.",
            "src/researchclaw/pipeline/runner.py",
            ("researchclaw/pipeline/stages.py", "researchclaw/pipeline/contracts.py",
             "researchclaw/metaclaw_bridge/session.py", "researchclaw/adapters.py"),
            None, CLAW, "_write_checkpoint", CHECKPOINT, CHECKPOINT_STUBS, CHECKPOINTS,
        ),
    )
