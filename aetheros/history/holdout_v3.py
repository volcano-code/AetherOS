"""Three public ComfyUI behavior regressions. P2 covers cropping only, not guide addition."""

from . import checks_v3
from .holdout import Case
from .repository import Revision

CONTEXT = ("comfy/clip_vision.py", "comfy/sample.py", "comfy/sampler_helpers.py",
           "comfy_extras/nodes_mask.py")


class NumericCase(Case):
    def assess(self, module, native):
        return checks_v3.assess(self.key, module, native)


def cohort():
    return (
        NumericCase(
            "P1", 12882,
            Revision("fed8d5efa6b70d5b24c4c33cb643bfccc39d45b5", "69b6d612dcd246e3556682aff899bf69119f93b1"),
            Revision("8d752113007178d6fbdf09ef01473c5233802cf2", "01c72ccd6d7e94e934d7c362781925f7e19b3fd9"),
            "When splitting an image into rectangular tiles with high overlap, the grid of tile "
            "coordinates skips rows. For a 256 by 128 image, 256 by 64 tiles and 64 pixels of "
            "overlap, row starts should be 0, 16, 32, 48, 64. Transposing the dimensions should "
            "transpose the grid. Preserve edge alignment, rounding and normal overlap behavior.",
            checks_v3.TARGET["P1"], CONTEXT, None),
        NumericCase(
            "P2", 7085,
            Revision("6d45ffbe231040fc0d5b98e9a08986f604552161", "286dce28acc0be84882b7fde76fb082c01cd4f37"),
            Revision("872780d236ca5485f9f1393fbd2ae459d6055a84", "bb06e3c973cc2559bec546a88d906ded5cda20f0"),
            "Cropping guides from an LTXV video without keyframes empties the latent sequence. "
            "A four-frame clip with no guides should still have four samples and four noise mask "
            "entries, and the positive and negative conditioning should be preserved. Continue "
            "removing the guide frames and clearing their metadata when keyframes are present.",
            checks_v3.TARGET["P2"], CONTEXT, None),
        NumericCase(
            "P3", 12719,
            Revision("850e8b42ff67cec295edb686c4b85dc7811f5e7f", "65deae1f8c2c914c0275956b63a5cdb652c507b8"),
            Revision("4d79f4f0280da6c0a0e37123b9c80f24e2403536", "0f3142be3defe9a21f7c47b7261d7104a2b74c6b"),
            "A multi-step sampler crashes in context windows when an intermediate timestep falls "
            "between scheduled sample sigmas. With schedule [9, 6, 3], timesteps 6, 5, 3 should "
            "give step indices 1, 1, 2. Substeps must preserve the most recent full step. Keep "
            "the existing tolerance and first-match behavior for full steps.",
            checks_v3.TARGET["P3"], CONTEXT, None),
    )
