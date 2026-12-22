"""R4-09 offline behavior checks. The host never sends reference outputs to a container.

The public split returns bounded observations. Regression and independent splits return
counts and digests only. All tests import the full target module on an isolated backend.
Small dependency substitutes cover RGB operations, decoder arguments and API wrappers.
"""

from textwrap import indent

from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from . import admit_runner as runner
from .admission import require
from .admit_catalog import PYTEST_IMAGE
from .snapshot import digest

TARGET = {"Q1": "src/comfy_extras/nodes_mask.py",
          "Q2": "src/researchclaw/templates/converter.py",
          "Q3": "src/comfy_extras/nodes_audio.py",
          "Q4": "src/researchclaw/literature/models.py"}

STUBS = {
    "Q1": {
        "src/comfy_extras/__init__.py": b"",
        "src/comfy/__init__.py": b"",
        "src/comfy/utils.py": b"",
        "src/numpy.py": b"",
        "src/scipy/__init__.py": b"",
        "src/scipy/ndimage.py": b"",
        "src/node_helpers.py": b"",
        "src/folder_paths.py": b"",
        "src/nodes.py": b"MAX_RESOLUTION = 16384\nSaveImage = object\n",
        "src/torch.py": b"""
import builtins
int = builtins.int
float = float32 = builtins.float

# One row of independent RGB pixels. Keep the transformations component-wise.
class Pixel:
    def __init__(self, rgb):
        self.rgb = rgb
    def __mul__(self, factor):
        return Pixel([value * factor for value in self.rgb])
    def round(self):
        return Pixel([round(value) for value in self.rgb])
    def to(self, dtype):
        return Pixel([dtype(value) for value in self.rgb])
    def __getitem__(self, ix):
        assert ix[:3] == (slice(None),) * 3
        return self.rgb[ix[3]]

# Comparison and where preserve tensor-style casts. Accept both common forms
# of mask generation while detecting a missing conversion from integer output.
class Integer(int):
    def __add__(self, other):
        return Integer(int(self) + other)
    def __eq__(self, other):
        return Integer(int(self) == other)
    def float(self):
        return float(self)
    def to(self, dtype):
        return dtype(self)

class Floating(float):
    def float(self):
        return float(self)
    def to(self, dtype):
        return dtype(self)

def clamp(pixel, low, high):
    return Pixel([min(high, max(low, value)) for value in pixel.rgb])

def bitwise_left_shift(value, n):
    return Integer(value << n)

def where(test, yes, no):
    cast = Floating if isinstance(yes, float) or isinstance(no, float) else Integer
    return cast(yes if test else no)
""",
    },
    "Q2": {
        "src/researchclaw/__init__.py": b"",
        "src/researchclaw/templates/__init__.py": b"",
        "src/researchclaw/templates/conference.py": b"ConferenceTemplate = object\n",
    },
    "Q3": {
        "src/comfy_extras/__init__.py": b"",
        "src/comfy/__init__.py": b"",
        "src/comfy/model_management.py": b"",
        "src/folder_paths.py": b"",
        "src/node_helpers.py": b"",
        "src/av.py": b"",
        "src/torchaudio.py": b"",
        "src/typing_extensions.py": b"def override(fn): return fn\n",
        "src/comfy_api/__init__.py": b"",
        "src/comfy_api/latest.py": b"""
class IO:
    ComfyNode = object
    @staticmethod
    def NodeOutput(*items):
        return items
ComfyExtension = UI = object
""",
        "src/torch.py": b"""
class Scale:
    def __init__(self, value):
        self.value = value
    def __mul__(self, factor):
        return Scale(self.value * factor)
    def __lt__(self, threshold):
        return self.value < threshold
    def __setitem__(self, which, value):
        if which:
            self.value = value

def std(data, dim, keepdim):
    assert dim == [1, 2] and keepdim
    return Scale(data.deviation)
""",
    },
    "Q4": {
        "src/researchclaw/__init__.py": b"",
        "src/researchclaw/literature/__init__.py": b"",
    },
}

MASK = """
from comfy_extras.nodes_mask import ImageColorToMask
from torch import Pixel

def observe(data):
    pixels, packed = data
    values = []
    for rgb in pixels:
        mask, = ImageColorToMask().image_to_mask(Pixel(rgb), packed)
        if not isinstance(mask, float):
            return "wrong mask type"
        values.append(mask)
    return values
"""


def _mask(suite):
    if suite == "public":
        return [
            (([[1, 0, 0]], 0xFF0000), [1.0]),
            (([[1, 0, 0]], 0x0000FF), [0.0]),
            (([[0, 0, 0]], 0), [1.0]),
        ]
    if suite == "regression":
        return [
            (([[0, 0, 1]], 255), [1.0]),
            (([[0, 1, 0]], 0x00FF00), [1.0]),
            (([[1, 1, 1]], 0xFFFFFF), [1.0]),
            (([[0, 1, 1]], 0xFFFF00), [0.0]),
            (([[0, 0, 0]], 1), [0.0]),
        ]
    return [
        (([[1, 0, 1], [1, 0, 0], [1, 0, 1]], 0xFF00FF), [1.0, 0.0, 1.0]),
        (([[0.5, 0, 0], [0.49, 0, 0]], 0x800000), [1.0, 0.0]),
        (([[1.3, -0.4, 0]], 0xFF0000), [1.0]),
        (([[0, 1/255, 2/255]], 258), [1.0]),
        (([[0, 0.5, 0.25]], 0x008040), [1.0]),
        (([[0, 0, 1], [0, 1, 0]], 0), [0.0, 0.0]),
    ]


LATEX = """
from researchclaw.templates.converter import _escape_latex as observe
"""


def _latex(suite):
    if suite == "public":
        return [("A~B", r"A\textasciitilde{}B"), ("a^b", r"a\textasciicircum{}b"),
                ("$x^2$", "$x^2$")]
    if suite == "regression":
        return [
            ("~", r"\textasciitilde{}"),
            ("^", r"\textasciicircum{}"),
            ("x~^y", r"x\textasciitilde{}\textasciicircum{}y"),
            ("plain title", "plain title"),
            ("_#&%", r"\_\#\&\%"),
        ]
    return [
        ("$a^3$~b", r"$a^3$\textasciitilde{}b"),
        (r"\(u~v\)^", r"\(u~v\)\textasciicircum{}"),
        (r"\emph{A^B} ^", r"\emph{A^B} \textasciicircum{}"),
        ("é~é & ^^", r"é\textasciitilde{}é \& \textasciicircum{}\textasciicircum{}"),
        ("", ""),
        ("t~t~", r"t\textasciitilde{}t\textasciitilde{}"),
    ]


AUDIO = """
from comfy_extras.nodes_audio import VAEDecodeAudio, VAEDecodeAudioTiled, vae_decode_audio

class Waveform:
    def __init__(self, deviation):
        self.deviation = deviation
        self.sample = 4.0
    def movedim(self, src, dst):
        assert (src, dst) == (-1, 1)
        return self
    def __itruediv__(self, scale):
        self.sample /= scale.value
        return self

class Decoder:
    def __init__(self, rate, deviation):
        self.deviation = deviation
        self.events = []
        if rate is not None:
            self.audio_sample_rate = rate
    def decode(self, data):
        assert data == "frames"
        self.events.append("plain")
        return Waveform(self.deviation)
    def decode_tiled(self, data, *, tile_x=None, tile_y=None, overlap=None):
        assert data == "frames"
        self.events.append(f"tile_x={tile_x},tile_y={tile_y},overlap={overlap}")
        return Waveform(self.deviation)

def observe(data):
    size, overlap, rate, override, deviation = data
    decoder = Decoder(rate, deviation)
    samples = {"samples": "frames"}
    if override is not None:
        samples["sample_rate"] = override
    if independent:
        if size is None:
            result, = VAEDecodeAudio.execute(decoder, samples)
        else:
            result, = VAEDecodeAudioTiled.execute(decoder, samples, size, overlap)
    else:
        result = vae_decode_audio(decoder, samples, size, overlap)
    return [decoder.events, result["sample_rate"], result["waveform"].sample]
"""


def _audio(suite):
    # Independent examples call the node entry points and vary both sources of sample rate.
    if suite == "public":
        rows = [
            ((256, 32, 48000, None, 0.0), "tile_x=256,tile_y=256,overlap=32", 48000, 4.0),
            ((512, 64, 48000, None, 0.0), "tile_x=512,tile_y=512,overlap=64", 48000, 4.0),
            ((None, None, 44100, None, 0.0), "plain", 44100, 4.0),
        ]
    elif suite == "regression":
        rows = [
            ((128, 0, 8000, None, 0.1), "tile_x=128,tile_y=128,overlap=0", 8000, 4.0),
            ((1024, 128, 48000, None, 0.4), "tile_x=1024,tile_y=1024,overlap=128", 48000, 2.0),
            ((64, 16, None, None, 0.0), "tile_x=64,tile_y=64,overlap=16", 44100, 4.0),
            ((None, None, None, None, 0.0), "plain", 44100, 4.0),
            ((None, None, 24000, 8000, 0.8), "plain", 8000, 1.0),
        ]
    else:
        rows = [
            ((32, 8, 8000, 22050, 0.0), "tile_x=32,tile_y=32,overlap=8", 22050, 4.0),
            ((4096, 8, None, 44100, 0.4), "tile_x=4096,tile_y=4096,overlap=8", 44100, 2.0),
            ((8192, 1024, 44100, 16000, 0.8), "tile_x=8192,tile_y=8192,overlap=1024", 16000, 1.0),
            ((160, 24, None, None, 0.2), "tile_x=160,tile_y=160,overlap=24", 44100, 4.0),
            ((None, None, 48000, None, 0.4), "plain", 48000, 2.0),
            ((None, None, None, 96000, 0.1), "plain", 96000, 4.0),
        ]
    return [(args, [[event], rate, sample]) for args, event, rate, sample in rows]


BIB = """
from researchclaw.literature.models import Author, Paper

def observe(data):
    title, year, author, venue, custom = data
    p = Paper("fixture", title, authors=(Author(author),) if author else (),
              year=year, venue=venue, _bibtex_override=custom)
    result = p.to_bibtex()
    if independent:
        return result
    return [line.strip() for line in result.splitlines() if line.strip().startswith("year ")]
"""


def _bib(suite):
    if suite == "public":
        return [
            (("Networks", 0, "A. Brown", "", ""), ["year = {Unknown},"]),
            (("Parsing", 2020, "", "", ""), ["year = {2020},"]),
            (("Results", 0, "", "ICML", ""), ["year = {Unknown},"]),
        ]
    if suite == "regression":
        return [
            (("Vision", 0, "", "", ""), ["year = {Unknown},"]),
            (("Loss", 1995, "", "ICLR", ""), ["year = {1995},"]),
            (("Proof", 0, "V. North", "Journal", ""), ["year = {Unknown},"]),
            (("Paper", 2025, "A. Young", "CVPR", ""), ["year = {2025},"]),
            (("Graph", 0, "", "", "  @manual{external}  "), []),
        ]
    # Whole-entry comparisons catch edits to the citation key, venue classification or override.
    return [
        (("Topic", 0, "", "", ""),
         "@article{anon0000topic,\n  title = {Topic},\n  author = {Unknown},\n  year = {Unknown},\n}"),
        (("Image", 0, "A Li", "ICML", ""),
         "@inproceedings{li0000image,\n  title = {Image},\n  author = {A Li},\n"
         "  year = {Unknown},\n  booktitle = {ICML},\n}"),
        (("Signals", 2012, "", "Science", ""),
         "@article{anon2012signals,\n  title = {Signals},\n  author = {Unknown},\n"
         "  year = {2012},\n  journal = {Science},\n}"),
        (("Solver", 2024, "A Wu", "", ""),
         "@article{wu2024solver,\n  title = {Solver},\n  author = {A Wu},\n  year = {2024},\n}"),
        (("Systems", 0, "", "", " @book{foo}  "), "@book{foo}"),
        (("Tiny", 2000, "", "", "\n@misc{unmodified}\n"), "@misc{unmodified}"),
    ]


CASES = {"Q1": (MASK, _mask), "Q2": (LATEX, _latex), "Q3": (AUDIO, _audio), "Q4": (BIB, _bib)}
SUITES = ("public", "regression", "independent")

# All candidate code executes in this offline harness. Report bounded, deterministic
# JSON observations or the type of an exception, never a traceback or exception text.
DRIVER = """
except Exception as exc:
    observations = ["error:" + type(exc).__name__] * len(cases)
else:
    import json
    observations = []
    for args in cases:
        try:
            value = json.dumps(observe(args), sort_keys=True, ensure_ascii=False,
                               allow_nan=False, separators=(",", ":"))
            if len(value.encode()) > 1024:
                value = "error:Oversize"
            observations.append(value)
        except Exception as exc:
            observations.append("error:" + type(exc).__name__)
"""


def check_split(key):
    """Case data, not just test names, must be disjoint across all three suites."""
    used = set()
    for suite in SUITES:
        cases = CASES[key][1](suite)
        inputs = {canonical_json(x) for x, _ in cases}
        require(len(inputs) == len(cases) >= 2 and not used & inputs, "overlapping examples")
        used.update(inputs)


def _describe(key, args):
    if key == "Q1":
        return f"RGB={args[0][0]}, color={args[1]:#08x}"
    if key == "Q2":
        return args
    if key == "Q3":
        return f"tile={args[0]}, overlap={args[1]}, rate={args[2]}"
    return f"title={args[0]}, year={args[1]}, author={args[2]!r}, venue={args[3]!r}"


def build(key, suite):
    require(key in CASES and suite in SUITES, "unknown fixture")
    driver, examples = CASES[key]
    inputs, expected = zip(*examples(suite), strict=True)
    header = f"cases = {inputs!r}\nindependent = {suite == 'independent'}\ntry:\n"
    code = (header + indent(driver, "    ") + DRIVER).encode()
    return code, inputs, [canonical_json(value) for value in expected]


def run(key, module, suite):
    require(type(module) is bytes and 0 < len(module) <= 512 * 1024, "invalid module")
    code, inputs, expected = build(key, suite)
    target = TARGET[key]
    files = {**runner.envelope(()), **STUBS[key], target: module, "independent.py": code}
    observed, receipt = runner.execute(PYTEST_IMAGE, files, target)
    require(type(observed) is list and all(type(s) is str and len(s.encode()) <= 1024 for s in observed),
            "malformed fixture result")
    result = dict(receipt, suite=suite, backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                  collection_sha256=runner.fingerprint([digest(code), runner.hashes(STUBS[key]), expected]),
                  **runner.grade_independent(observed, expected))
    if suite == "public":
        result["examples"] = [dict(input=_describe(key, item), expected=wanted, actual=actual,
                                   passed=actual == wanted)
                              for item, wanted, actual in zip(inputs, expected, observed, strict=True)]
    return result
