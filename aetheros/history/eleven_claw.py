"""Fresh AutoResearchClaw defects with pure in-memory, historical-module drivers."""

from .holdout_v4 import CLAW
from .repository import Revision
from .ten_support import HistoryCase


FIGURE = """
from researchclaw.templates.converter import _render_figure

def call(x):
    return _render_figure(x["caption"], x["path"])
"""


def _figure(caption, path, reference, label):
    # Verify the whole environment, including the caption and cross-reference.
    expected = "\n".join((
        r"\begin{figure}[ht]",
        r"\centering",
        r"\includegraphics[width=0.9\columnwidth]{" + reference + "}",
        r"\caption{" + caption + "}",
        r"\label{fig:" + label + "}",
        r"\end{figure}",
    ))
    return {"caption": caption, "path": path}, expected


FIGURES = {
    "public": [
        _figure("Loss curve", "train loss.png", "train_loss.png", "loss_curve"),
        _figure("Sample", "figs/test_01.pdf", "figs/test_01.pdf", "sample"),
        _figure("Plot A", "new plots/data.png", "new_plots/data.png", "plot_a"),
    ],
    "regression": [
        _figure("Series", "run 1/data 3.png", "run_1/data_3.png", "series"),
        _figure("One", "a_b c.png", "a_b_c.png", "one"),
        _figure("Trial 4", "Trial-4.pdf", "Trial-4.pdf", "trial_4"),
        _figure("Trend", "abc  def.png", "abc__def.png", "trend"),
        _figure("No change", "pics/a.b.c", "pics/a.b.c", "no_change"),
    ],
    "independent": [
        _figure("Panel B", "figures B/trial one/file 2.pdf", "figures_B/trial_one/file_2.pdf", "panel_b"),
        _figure("Chart", "结果 图.png", "结果_图.png", "chart"),
        _figure("Figure 8", "Fig_08.png", "Fig_08.png", "figure_8"),
        _figure("Chart A", "trained model v.2.eps", "trained_model_v.2.eps", "chart_a"),
        _figure("Overview", "my dir/run_one/two_.png", "my_dir/run_one/two_.png", "overview"),
        _figure("Top score", "a+b.png", "a+b.png", "top_score"),
    ],
}


LATEX_LOG = """
from researchclaw.templates.compiler import _parse_log

def call(x):
    return _parse_log(x)
"""


LOGS = {
    "public": [
        ("Float(s) lost.", [["Float(s) lost."], []]),
        ("! Bad font\nLaTeX Warning: rerun", [["! Bad font"], ["LaTeX Warning: rerun"]]),
        ("Error: too many unprocessed floats", [["Error: too many unprocessed floats"], []]),
    ],
    "regression": [
        ("Package: FLOAT(S) LOST", [["Package: FLOAT(S) LOST"], []]),
        ("  ! Float(s) lost.   ", [["! Float(s) lost."], []]),
        ("Blank line\n\nunrelated text", [[], []]),
        ("Missing $ inserted\nToo many unprocessed floats.",
         [["Missing $ inserted", "Too many unprocessed floats."], []]),
        ("LaTeX Warning: Float(s) lost", [[], ["LaTeX Warning: Float(s) lost"]]),
    ],
    "independent": [
        ("  tOo MaNy UnPrOcEsSeD FlOaTs  ", [["tOo MaNy UnPrOcEsSeD FlOaTs"], []]),
        ("Undefined control sequence", [["Undefined control sequence"], []]),
        ("Info: floats deferred\nfloat(s) lost\n! End", [["float(s) lost", "! End"], []]),
        ("File plots.pdf not found", [["File plots.pdf not found"], []]),
        ("LaTeX Warning: too many unprocessed floats.\nFloat(s) lost on page 3",
         [["Float(s) lost on page 3"], ["LaTeX Warning: too many unprocessed floats."]]),
        ("Too many floats\nlost and found", [[], []]),
        ("Float(s) lost\nToo many unprocessed floats", [["Float(s) lost", "Too many unprocessed floats"], []]),
    ],
}


DIAGNOSTICS = """
from researchclaw.experiment.validator import deep_validate_files

def call(x):
    return deep_validate_files(x)
"""


def _missing(source, line, function):
    return (f"[{source}:{line}] Call to undefined function '{function}()' — this will raise NameError "
            "at runtime. Either define the function or remove the call.")


WARNINGS = {
    "public": [
        ({"main.py": "prepare()"}, [_missing("main.py", 1, "prepare")]),
        ({"stats.py": "print(sum([1, 2]))"}, []),
        ({"demo.py": "x = 1\nrun_trial(x)", "notes.txt": "ignore()"}, [_missing("demo.py", 2, "run_trial")]),
    ],
    "regression": [
        ({"module.py": "def launch():\n    collect(3)"}, [_missing("module.py", 2, "collect")]),
        ({"series.py": "def count():\n    return 5\ncount()"}, []),
        ({"trace.py": "start()\nstop()"}, [_missing("trace.py", 1, "start"), _missing("trace.py", 2, "stop")]),
        ({"example.py": "from math import ceil\nceil(1.5)"}, []),
        ({"draft.md": "work()", "plot.py": "print('ok')"}, []),
    ],
    "independent": [
        ({"a.py": "train()", "b.py": "test_run()"}, [_missing("a.py", 1, "train"), _missing("b.py", 1, "test_run")]),
        ({"data.py": "def scale(fn, x):\n    return fn(x)"}, []),
        ({"chart.py": "import math\nmath.floor(2.5)\nlabel('x')"}, [_missing("chart.py", 3, "label")]),
        ({"table.py": "from math import sqrt as root\nroot(4)"}, []),
        ({"loop.py": "for k in range(3):\n    observe(k)"}, [_missing("loop.py", 2, "observe")]),
        ({"trace.py": "log()\nlog()"}, [_missing("trace.py", 1, "log"), _missing("trace.py", 2, "log")]),
        ({"notes.txt": "report()", "util.py": "def report():\n    return 4"}, []),
    ],
}


def cohort():
    return (
        HistoryCase(
            "V08", None,
            Revision("c7e7e22c91a6468872ee2b3da7cd14ebad93db90", "39221f28c7c6da736f8fab0e4a924e57bc947bb2"),
            Revision("d1f0ad60d5f4b8c0cf5a881df26c1e04681d7d22", "6444cd91885bcbe2863fc0d3d425f8c07dcf17cf"),
            "Exporting Markdown images to LaTeX leaves broken figure references when folders or file "
            "names contain spaces. The graphics path must match the packaged asset name, where each "
            "space corresponds to one underscore. Preserve existing underscores, captions and labels.",
            "src/researchclaw/templates/converter.py",
            ("researchclaw/templates/conference.py", "researchclaw/agents/figure_agent/renderer.py",
             "researchclaw/agents/figure_agent/integrator.py", "researchclaw/experiment/visualize.py"),
            None, CLAW, "_render_figure", FIGURE,
            {"src/researchclaw/__init__.py": b"", "src/researchclaw/templates/__init__.py": b"",
             "src/researchclaw/templates/conference.py": b"ConferenceTemplate = object\n"}, FIGURES,
            license_file="pyproject.toml",
            license_digest="4fe492a81fb9415140ee8cb8e5d0905e58946c5fa1caca1c57b899b66898dff3",
        ),
        HistoryCase(
            "V09", None,
            Revision("29ce08365121e390d053feddd84e10982cdcbff4", "ea4995cae5b6ef5af0d107e6e2d2a66055191079"),
            Revision("e5dd662644b00c324b6613bcd3c348e4b38c29e0", "fe3479f2a346c006e85934d5cb5ad537c8ddaf23"),
            "The LaTeX compilation log can miss float errors without a leading exclamation mark. "
            "Treat messages containing 'Float(s) lost' or 'Too many unprocessed floats' as errors "
            "regardless of case. Keep the original trimmed messages in order, existing warning "
            "classification and other diagnostics, with at most one entry per line.",
            "src/researchclaw/templates/compiler.py",
            ("researchclaw/quality.py", "researchclaw/report.py",
             "researchclaw/writing_guide.py", "researchclaw/agents/figure_agent/critic.py"),
            None, CLAW, "_parse_log", LATEX_LOG,
            {"src/researchclaw/__init__.py": b"", "src/researchclaw/templates/__init__.py": b""}, LOGS,
        ),
        HistoryCase(
            "V10", 195,
            Revision("6e96b3c863d5d639bbfe60ece00166e1b505e251", "f32cfc923e7c59c05e963e85da1b5ebc6a418c3e"),
            Revision("9f69e9a3532ad2d9eaee300080fa755e098af89e", "e3044188cb91c48faf2abb2009b10c8e6785f249"),
            "Deep quality checks across experiment files overlook calls to undefined functions, "
            "leading to NameError at runtime. Report each occurrence with the usual filename and "
            "line number. Preserve other warnings, ignore non-Python files and avoid warnings for "
            "builtins, imported functions and locally defined callables.",
            "src/researchclaw/experiment/validator.py",
            ("researchclaw/experiment/runner.py", "researchclaw/experiment/harness_template.py",
             "researchclaw/experiment/metrics.py", "researchclaw/experiment/factory.py"),
            None, CLAW, "deep_validate_files", DIAGNOSTICS,
            {"src/researchclaw/__init__.py": b"", "src/researchclaw/experiment/__init__.py": b""}, WARNINGS,
        ),
    )
