"""Click admission contracts. Drivers observe only, expected values stay on the host."""

ISSUE = {
    "C1": (
        "A boolean switch whose activation value is false also returns false when omitted, "
        "even though its configured default is true. Preserve literal boolean defaults and "
        "explicit switches. Keep default activation for non-boolean feature switches."
    ),
    "C2": (
        "An interactive option displays its underlying value instead of a configured "
        "descriptive default label. Show the label consistently with help, including "
        "direct terminal prompts and choice options. Do not change the value returned "
        "on empty input or the behavior of hidden defaults."
    ),
}

NATIVE = {
    "C1": (
        "upstream/test_options.py::test_flag_value_and_default",
        "upstream/test_options.py::test_bool_flag_pair_default",
        "upstream/test_termui.py::test_flag_value_prompt",
    ),
    "C2": (
        "upstream/test_options.py::test_show_default_string",
        "upstream/test_options.py::test_string_show_default_shows_custom_string_in_prompt",
        "upstream/test_termui.py::test_string_show_default_in_prompt",
        "upstream/test_termui.py::test_false_show_default_cause_no_default_display_in_prompt",
    ),
}

DRIVER = {
    "C1": '''
import click
from click.testing import CliRunner
from click.types import BoolParamType


class Toggle(BoolParamType):
    pass


def observe(kind, default, activation, args, overrides=None):
    @click.command()
    @click.option("--mode", is_flag=True, type=kind, default=default, flag_value=activation)
    def command(mode):
        source = click.get_current_context().get_parameter_source("mode")
        return [mode, source.name]

    result = CliRunner().invoke(command, args, default_map=overrides, standalone_mode=False)
    return [result.exit_code, result.return_value]


observations = [
    observe(Toggle(), True, False, []),
    observe(Toggle(), True, False, ["--mode"]),
    observe(click.BOOL, True, False, [], {"mode": False}),
    observe(bool, None, False, []),
    observe(str, True, "compact", []),
    observe(str, "verbose", "compact", ["--mode"]),
    observe(int, True, 17, []),
]
''',
    "C2": r'''
import click
from click.testing import CliRunner


def observe(label, default, kind, answer, direct=False, choices=True):
    @click.command()
    def ask():
        return click.prompt("Region", default=default, type=kind, show_default=label,
                            show_choices=choices)

    @click.command()
    @click.option("--region", prompt="Region", default=default, type=kind,
                  show_default=label, show_choices=choices)
    def option(region):
        return region

    result = CliRunner().invoke(ask if direct else option, [], input=answer + "\n",
                                standalone_mode=False)
    return [result.exit_code, result.output.partition(":")[0], result.return_value]


regions = click.Choice(["east", "west"])
observations = [
    observe("preferred", "west", regions, ""),
    observe("preferred", "west", regions, "east", direct=True, choices=False),
    observe("tenant setting", lambda: "local", str, ""),
    observe(False, "private", str, ""),
    observe(True, 11, int, "7"),
    observe("auto", 23, int, "", direct=True),
    observe("", "saved", str, "", direct=True),
]
''',
}

EXPECTED = {
    "C1": [
        [0, [True, "DEFAULT"]],
        [0, [False, "COMMANDLINE"]],
        [0, [False, "DEFAULT_MAP"]],
        [0, [None, "DEFAULT"]],
        [0, ["compact", "DEFAULT"]],
        [0, ["compact", "COMMANDLINE"]],
        [0, [17, "DEFAULT"]],
    ],
    "C2": [
        [0, "Region (east, west) [(preferred)]", "west"],
        [0, "Region [(preferred)]", "east"],
        [0, "Region [(tenant setting)]", "local"],
        [0, "Region", "private"],
        [0, "Region [11]", 7],
        [0, "Region [(auto)]", 23],
        [0, "Region", "saved"],
    ],
}

NOTE = {
    "C1": "只识别布尔类型本身，遗漏继承布尔参数类型的开关。",
    "C2": "普通选项显示自定义标签，选择型选项仍显示原始默认值。",
}

_EDITS = {
    "C1": (
        "src/click/core.py",
        b"if value is True and self.is_flag and not self.is_bool_flag:",
        b"if value is True and self.is_flag and type(self.type) is not types.BoolParamType:",
    ),
    "C2": (
        "src/click/termui.py",
        b"if isinstance(show_default, str):",
        b"if isinstance(show_default, str) and not isinstance(type, Choice):",
    ),
}


def wrong(case: str, fixed: dict[str, bytes]) -> dict[str, bytes]:
    if case not in _EDITS:
        raise ValueError("unknown click case")
    path, before, after = _EDITS[case]
    if path not in fixed or fixed[path].count(before) != 1:
        raise ValueError("unexpected Click fixture")
    return {path: fixed[path].replace(before, after)}
