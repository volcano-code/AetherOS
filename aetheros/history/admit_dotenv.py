"""Offline python-dotenv CLI regressions. Driver output is scored only on the host."""

TARGET = "src/dotenv/cli.py"

ISSUE = {
    "D1": (
        "A CLI value lookup treats an explicitly empty string as missing. Empty values "
        "must succeed and print one newline. Missing and bare keys must still fail "
        "silently. Preserve all content of a nonempty value."
    ),
    "D2": (
        "When launching a command with --no-override, a variable expanded from an "
        "earlier file entry can disagree with the value actually inherited by the child. "
        "Respect process precedence during interpolation, including empty values, and "
        "retain file precedence with --override."
    ),
}

NATIVE = {
    "D1": (
        "tests/test_cli.py::test_get_existing_value",
        "tests/test_cli.py::test_get_empty_string_value",
        "tests/test_cli.py::test_get_value_without_equals",
        "tests/test_cli.py::test_get_non_existent_value",
        "tests/test_cli.py::test_get_non_existent_file",
        "tests/test_cli.py::test_get_not_a_file",
    ),
    "D2": (
        "tests/test_cli.py::test_run_interpolation_respects_override",
        "tests/test_cli.py::test_run_with_command_flags",
    ),
}

# Both drivers create all their data inside the temporary, networkless test container.
DRIVER = {
    "D1": r'''
from pathlib import Path
from tempfile import TemporaryDirectory
from click.testing import CliRunner
from dotenv.cli import cli

observations = []
with TemporaryDirectory() as folder:
    config = Path(folder) / "case.env"
    runner = CliRunner()
    for text in [
        'COLOR=""\n',
        "COLOR=''\n",
        "COLOR=blue\nCOLOR=\n",
        'COLOR="  pale blue  "\n',
        "COLOR=0\n",
        "COLOR # bare\n",
        "OTHER=green\n",
    ]:
        config.write_text(text, encoding="utf-8")
        result = runner.invoke(cli, ["--file", str(config), "get", "COLOR"])
        observations.append([result.exit_code, result.output])
''',
    "D2": r'''
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

observations = []
child = (
    "import os, json; "
    "print(json.dumps([os.environ.get(k) for k in ('FIRST', 'NEXT', 'LAST')]))"
)
chain = "FIRST=local\nNEXT=${FIRST}/file\nLAST=${NEXT}/end\n"
fallback = "FIRST=${NONE:-local}\nNEXT=${FIRST:-other}\nLAST=${NEXT}/end\n"
with TemporaryDirectory() as folder:
    config = Path(folder) / "case.env"
    for mode, given, text in [
        ("--no-override", {"FIRST": "external"}, chain),
        ("--override", {"FIRST": "external", "NEXT": "old"}, chain),
        ("--no-override", {"NEXT": "manual"}, chain),
        ("--no-override", {"FIRST": ""}, fallback),
        ("--no-override", {}, fallback),
        ("--no-override", {"FIRST": "external"}, fallback),
        ("--no-override", {}, "FIRST\nNEXT=${UNKNOWN}\nLAST=${NEXT:-x}\n"),
    ]:
        config.write_text(text, encoding="utf-8")
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin",
               "PYTHONPATH": os.environ["PYTHONPATH"], **given}
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "dotenv", "--file", str(config), "run", mode,
             sys.executable, "-B", "-c", child],
            cwd=folder, env=env, capture_output=True, text=True, timeout=4, check=True,
        )
        if proc.stderr:
            raise ValueError("unexpected CLI diagnostics")
        observations.append(json.loads(proc.stdout))
''',
}

EXPECTED = {
    "D1": [[0, "\n"], [0, "\n"], [0, "\n"], [0, "  pale blue  \n"], [0, "0\n"], [1, ""], [1, ""]],
    "D2": [
        ["external", "external/file", "external/file/end"],
        ["local", "local/file", "local/file/end"],
        ["local", "manual", "manual/end"],
        ["", "", "/end"],
        ["local", "local", "local/end"],
        ["external", "external", "external/end"],
        [None, "", ""],
    ],
}

NOTE = {
    "D1": "错误对照区分空值与缺项，但输出前去掉了引号内应保留的首尾空格。",
    "D2": "错误对照采用正确的变量展开优先级，却丢弃了要传给子进程的空字符串。",
}


def wrong(case: str, fixed: dict[str, bytes]) -> dict[str, bytes]:
    changes = {
        "D1": (b"click.echo(values[key])", b"click.echo(values[key].strip())"),
        "D2": (b"if v is not None and (override or k not in os.environ)",
               b"if v and (override or k not in os.environ)"),
    }
    if case not in changes:
        raise ValueError("unknown dotenv task")
    previous, replacement = changes[case]
    source = fixed[TARGET]
    if source.count(previous) != 1:
        raise ValueError("unexpected dotenv revision")
    return {TARGET: source.replace(previous, replacement)}
