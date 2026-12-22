"""Reviewed R4-04 catalog v1. Only the first parent and public issue reach localization."""

from . import admit_click, admit_dotenv, admit_humanize
from .repository import Defect, Repository, Revision

VERSION = 1
PYTEST_IMAGE = "sha256:013171f2eeff258e5f02253e73940ae65f0a2d02fd2fdeaf86c3c15fa67b51cd"
DOTENV_IMAGE = "sha256:94f93f3306fb9effc390dc7a5e3387621feefca2d84023fc3630db5ddd7ad078"


def modules(package, names):
    return tuple(f"src/{package}/{name}.py" for name in names.split())


HUMANIZE = Repository(
    "python-humanize/humanize", "humanize", "LICENCE",
    "8ba6c18112a431400ad3c743f70670079b302545d98884fc2f28a91c383a0380",
    modules("humanize", "filesize i18n lists number time"),
)
DOTENV = Repository(
    "theskumar/python-dotenv", "dotenv", "LICENSE",
    "80619b7049f08c81683ad0e01f08f257a840652dd71ee83146d36658c7d2c2b9",
    modules("dotenv", "cli main parser variables"),
)
CLICK = Repository(
    "pallets/click", "click", "LICENSE.txt",
    "9a8ad106a394e853bfe21f42f4e72d592819a22805d991b5f3275029292b658d",
    modules("click", "core decorators formatting parser termui types utils"),
)
CLICK_BASE = Revision("60cad4ad6583bf885c62d6f4597f3555d1ee1a0f",
                      "9a1ffc797d65717c58ccf8518cda7c84953dc6b4")
CLICK_NEXT = Revision("8c95c73bd5ef89eac638f85f1904a104ba4b1a32",
                      "7d46e30d642f1f5b8c3cafe5906f037828adb317")
CASES = (
    Defect("H1", HUMANIZE, 318,
           Revision("013969a1f7eef437f3c5e13dbd76b5466008fab8",
                    "6ce3226c042db05a6b8dcf8b32b680d1a20d02c1"),
           Revision("0a06a3d4a12113cd5f3d0df0cfbb3e27d92499eb",
                    "fe179a9bc25065a2029f9275ac4fbe8919fede51"),
           modules("humanize", "lists")),
    Defect("H2", HUMANIZE, 329,
           Revision("7574e0cc377d80db0d2756fc2c5e0b8799a6f8b4",
                    "095fb951de37cf64ee845184458f075c12c33646"),
           Revision("823ad6096e1e5ba82ea876ce761fc2efebd76157",
                    "b32f74b1d9c0d8ec49222dc391c543cfaa4ccd65"),
           modules("humanize", "filesize")),
    Defect("D1", DOTENV, 700,
           Revision("58f2d7c112235b347040bb5cb579d4ebc0a0ad91",
                    "b55a743de991a2bc13cdcd8181a3c82a9d3912e6"),
           Revision("f215c0274dc4c310e5ca5feb4c6bddade25ece21",
                    "87027b80624ac4cf35274f0daabf0183e2a53b80"),
           modules("dotenv", "cli")),
    Defect("D2", DOTENV, 698,
           Revision("a00cb2eed0704cd6d2071b2004c37e95ccc86ee5",
                    "9d1f2ecb741b9644d593b1488c5373a09db151c7"),
           Revision("e0310e5bb3f2b701b11bbc007ca0c82c1bd56f38",
                    "1a9755dfaadb2659fec33252064a07205e03b121"),
           modules("dotenv", "cli")),
    Defect("C1", CLICK, 3239, CLICK_BASE, CLICK_NEXT, modules("click", "core")),
    Defect("C2", CLICK, 3328, CLICK_NEXT,
           Revision("76552ff1e8c85837f911fc34037e702ae4327eda",
                    "e736f5ff2ab0514f2571d65c1d96b4445d451a86"),
           modules("click", "core termui")),
)

CONTRACTS = {HUMANIZE: admit_humanize, DOTENV: admit_dotenv, CLICK: admit_click}
