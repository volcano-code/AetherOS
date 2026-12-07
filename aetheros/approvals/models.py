"""Small shared contracts for the authenticated approval boundary."""

from dataclasses import dataclass, field
from datetime import datetime


class ApprovalError(RuntimeError):
    """A bounded public error code; never include tokens or private source text."""

    def __init__(self, code: str, status_code: int = 400) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Host-derived identity and the exact revocation snapshot used by a request.

    This is an internal value, never an object decoded from client JSON. Its
    credential stream must be revalidated and CAS-guarded when writing a decision.
    """

    owner_id: str
    credential_id: str
    stream_id: str
    stream_head: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class CredentialGrant:
    """A host-issued credential, returned once to the provisioning caller."""

    credential_id: str
    owner_id: str
    expires_at: datetime
    token: str = field(repr=False)
