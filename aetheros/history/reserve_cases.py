"""Two fresh historical targets for a single post-development transfer check."""

import ast
from dataclasses import dataclass

from . import function_search, reserve_checks
from .admission import require
from .holdout import Case
from .holdout_v4 import CLAW, COMFY, CrossCase
from .repository import Revision


@dataclass(frozen=True)
class ReserveCase(CrossCase):
    """Retain repository, single-file patch application and provenance checks."""

    def assess(self, module, native):
        require(native is None, "unexpected native tests")
        return [reserve_checks.run(self.key, module, suite)
                for suite in ("regression", "independent")]

    def probe(self, module):
        return reserve_checks.run(self.key, module, "public")

    def admit(self, repo):
        reserve_checks.check_split(self.key)
        view = self.inputs(repo)
        require(len(view.files) == 5, "wrong retrieval scope")
        source = view.files[self.target]
        _check_complete(source, self.symbol)
        controls = Case.admit(self, repo)
        fixed, _ = self.judge_files(repo)
        public = dict(parent=self.probe(source), fixed=self.probe(fixed))
        for side in ("parent", "fixed"):
            suites = [public[side], *controls[side]]
            require([r["suite"] for r in suites] == list(reserve_checks.SUITES)
                    and len({r["collection_sha256"] for r in suites}) == 3
                    and all(0 < r["matched"] <= r["total"] for r in suites)
                    and all((r["matched"] == r["total"]) == (side == "fixed") for r in suites),
                    "inconclusive controls")
        require(public["parent"]["collection_sha256"] == public["fixed"]["collection_sha256"]
                and public["parent"]["total"] == public["fixed"]["total"]
                and all(not x["actual"].startswith("error:") for x in public["parent"]["examples"]),
                "unconfirmed public reproduction")
        return dict(controls, public=public)


def _check_complete(source, symbol):
    """An entire target function must fit the same excerpt budget as every other hit."""
    owner, _, name = symbol.rpartition(".")
    tree = ast.parse(source)
    if owner:
        tree, = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
    node, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    lines = source.split(b"\n")[node.lineno-1:node.end_lineno]
    require(len(b"\n".join(lines)) <= function_search.MAX_BYTES, "target would be truncated")


def cohort():
    return (
        ReserveCase(
            "K1", 11862,
            Revision("7eb959ce934da914523b455f9a6e7e0662690325",
                     "03475a69af984d6c9c05882e9bddc1e1765cd76a"),
            Revision("c9196f355ef5832daf55c4bbe8c6279dec509331",
                     "47e18cfef07bf410d8b60625b5901ef5df62066b"),
            "Resizing a portrait image or mask to a specified shorter side produces a square. "
            "The shorter side should equal the requested size and the longer side should "
            "preserve the aspect ratio, rounded to the nearest pixel. Preserve landscape and "
            "square outputs, batch and channel dimensions and the chosen resampling method.",
            reserve_checks.TARGET["K1"],
            ("comfy_extras/nodes_canny.py", "comfy_extras/nodes_image_compare.py",
             "comfy_extras/nodes_latent.py", "comfy_extras/nodes_morphology.py"),
            None, COMFY, "scale_shorter_dimension",
        ),
        ReserveCase(
            "K2", None,
            Revision("78bcab48fbd34dc7db50b2259521ecbaa9364732",
                     "59b228fd76683432ef0c44cec3df518f5bd24369"),
            Revision("9f1da99d08967b5ecaaa923f3c9c7cd71981b4e8",
                     "0a3279393fb13d8ea2536fd763ddf0547e039f5f"),
            "Agent callers expect JSON response objects but receive arrays or scalar values "
            "and fail while looking up fields. Return a dictionary for an object and None for "
            "other JSON values, including fenced responses. Keep object extraction from prose "
            "and the existing fallback for malformed output.",
            reserve_checks.TARGET["K2"],
            ("researchclaw/agents/figure_agent/critic.py", "researchclaw/agents/figure_agent/decision.py",
             "researchclaw/agents/figure_agent/integrator.py", "researchclaw/experiment/metrics.py"),
            None, CLAW, "BaseAgent._parse_json",
        ),
    )
