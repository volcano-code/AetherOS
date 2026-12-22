"""R4-09. Two repositories, four isolated historical defects and separate public examples."""

from dataclasses import dataclass
from pathlib import Path

from . import checks_v4, snapshot
from .admission import require
from .holdout import Case
from .repository import Revision

COMFY = "Comfy-Org/ComfyUI"
CLAW = "aiming-lab/AutoResearchClaw"
IMAGE_CONTEXT = ("comfy_extras/nodes_compositing.py", "comfy/clip_vision.py",
                 "comfy/sample.py", "comfy/sampler_helpers.py")
TEXT_CONTEXT = ("researchclaw/templates/conference.py", "researchclaw/quality.py",
                "researchclaw/literature/novelty.py", "researchclaw/report.py")


@dataclass(frozen=True)
class CrossCase(Case):
    """The host selects repositories and revisions. The issue contains only expected behavior."""

    pr: int | None
    repository: str
    symbol: str

    @property
    def license_path(self):
        # This older parent predates the standalone LICENSE. Both pyproject files declare MIT.
        return "pyproject.toml" if self.key == "Q4" else "LICENSE"

    @property
    def license_sha256(self):
        if self.repository == COMFY:
            return snapshot.LICENSE_SHA
        if self.key == "Q4":
            return "4fe492a81fb9415140ee8cb8e5d0905e58946c5fa1caca1c57b899b66898dff3"
        return "4242d33ac3c0a44060197a8d4c5e1c923c613c9aadd873001dcc73389161ac99"

    def directory(self, root):
        require(self.repository in (COMFY, CLAW), "unsupported profile")
        return Path(root) / self.repository.split("/")[1]

    def inputs(self, repo):
        return super().inputs(self.directory(repo))

    def judge_files(self, repo):
        return super().judge_files(self.directory(repo))

    def apply(self, repo, patch, expected):
        return super().apply(self.directory(repo), patch, expected)

    def spec(self, repo):
        return dict(super().spec(repo), repository=self.repository, license_path=self.license_path)

    def assess(self, module, native):
        require(native is None, "unexpected native tests")
        return [checks_v4.run(self.key, module, suite) for suite in ("regression", "independent")]

    def probe(self, module):
        return checks_v4.run(self.key, module, "public")

    def admit(self, repo):
        checks_v4.check_split(self.key)
        controls = super().admit(repo)
        source = self.inputs(repo).files[self.target]
        fixed, _ = self.judge_files(repo)
        p, f = self.probe(source), self.probe(fixed)
        require(p["collection_sha256"] == f["collection_sha256"]
                and 0 < p["matched"] < p["total"] == f["total"] == f["matched"],
                "bad public examples")
        return dict(controls, public=dict(parent=p, fixed=f))


def cohort():
    return (
        CrossCase("Q1", 8771,
                  Revision("9f1069290c53c738998204eb87e82e595808871f",
                           "e1cf0d50461b265ed5cc4a1f819517855be16556"),
                  Revision("34c8eeec065856e835e5ccebfceb2ea3b76110a7",
                           "c2649234023387cd1353c110db5bbad46311584a"),
                  "Converting an image color into a mask returns values outside the normalized "
                  "range. Pixels matching the selected packed RGB color should have a floating "
                  "mask value of 1.0, and all other pixels should be 0.0. Keep clamping, "
                  "rounding and exact color matching unchanged.",
                  checks_v4.TARGET["Q1"], IMAGE_CONTEXT, None, COMFY, "ImageColorToMask.image_to_mask"),
        CrossCase("Q2", None,
                  Revision("8d8e426a0fdd4d4072aee141b7398d4d843358f6",
                           "c0266319a206fddbcc45576a515837109fd97de8"),
                  Revision("258dae2bb28fabe0b0d3c4768aa7c3417e28e487",
                           "07c904ed8d76fb69cd6677dfdbfb4a0ec73cc10b"),
                  "LaTeX special characters in plain text titles and headings are not fully "
                  "escaped. A plain tilde (~) must render as \\textasciitilde{} and a plain "
                  "caret (^) as \\textasciicircum{}. Preserve math delimiters, existing LaTeX "
                  "commands and the current escaping of other special characters.",
                  checks_v4.TARGET["Q2"], TEXT_CONTEXT, None, CLAW, "_escape_latex"),
        CrossCase("Q3", 12738,
                  Revision("9ebee0a2179b361a24c20838c1848d7988320636",
                           "8eeff56a6426f01c8be871462e7d7357256d5736"),
                  Revision("dff0a4a15887383c90a031e3fd48ebc41f6928e7",
                           "5d37b5876c7b8a719eee6e482b558888daab3a04"),
                  "Tiled VAE audio decoding ignores the requested tile size along the time "
                  "axis. Both horizontal and vertical tile sizes must reflect the selected size. "
                  "Overlap, sample rate, waveform normalization and non-tiled decoding must "
                  "continue to work as before.",
                  checks_v4.TARGET["Q3"], IMAGE_CONTEXT, None, COMFY, "vae_decode_audio"),
        CrossCase("Q4", None,
                  Revision("46550e0654151c4e38d8c996cec5968db33388fe",
                           "215a3c26e501b0d5f5345766e221ad98c153eb6b"),
                  Revision("9d34d6a99b422d3f6a01c41b9af8e6a5f7f0ebaf",
                           "a196fb845cf09b3038f7d14ac8b855498acf0b78"),
                  "BibTeX generation from paper metadata omits the year field when the "
                  "publication year is missing (0). Generated entries always need a year, "
                  "using Unknown for missing years. Preserve known years, title, author, venue, "
                  "citation key and explicit overrides.",
                  checks_v4.TARGET["Q4"], TEXT_CONTEXT, None, CLAW, "Paper.to_bibtex"),
    )
