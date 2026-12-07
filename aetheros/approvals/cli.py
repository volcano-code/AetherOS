"""Host-only credential provisioning; secret values never go to stdout/argv."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys

from aetheros.delivery import DeliveryArtifactStore
from aetheros.ledger import SQLiteEventStore
from aetheros.tasks.workspace_review_store import _open_directory

from .credentials import ApprovalCredentials
from .models import ApprovalError


def write_private_token(path: Path, token: str) -> None:
    """Create a new 0600 token file in an existing, owner-only real directory."""
    path = Path(path).expanduser().absolute()
    if path.name in {"", ".", ".."}:
        raise ApprovalError("invalid_token_file")
    parent = _open_directory(path.parent)
    descriptor = None
    created = False
    try:
        metadata = os.fstat(parent)
        if stat.S_IMODE(metadata.st_mode) != 0o700 or metadata.st_uid != os.geteuid():
            raise ApprovalError("token_directory_must_be_private")
        try:
            descriptor = os.open(
                path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600, dir_fd=parent,
            )
        except FileExistsError:
            raise ApprovalError("token_file_already_exists", 409) from None
        created = True
        os.fchmod(descriptor, 0o600)
        pending = memoryview((token + "\n").encode("ascii"))
        while pending:
            count = os.write(descriptor, pending)
            if count <= 0:
                raise OSError("token write made no progress")
            pending = pending[count:]
        os.fsync(descriptor)
        os.fsync(parent)
    except BaseException:
        if created:
            os.unlink(path.name, dir_fd=parent)
            os.fsync(parent)
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(parent)


def open_credentials(data_dir: Path):
    """Open the explicit private host store; never discover environment secrets."""
    root_store = DeliveryArtifactStore(Path(data_dir).expanduser().absolute())
    with root_store._directory(write=True) as descriptor:
        database = "ledger.sqlite"
        try:
            fd = os.open(database, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=descriptor)
        except FileExistsError:
            fd = os.open(database, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=descriptor)
        try:
            metadata = os.fstat(fd)
            if (
                not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                or metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o600
            ):
                raise ApprovalError("ledger_file_must_be_private")
            os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(descriptor)
    store = SQLiteEventStore(root_store.root / "ledger.sqlite")
    try:
        credentials = ApprovalCredentials(store, DeliveryArtifactStore(root_store.root / "credentials"))
    except BaseException:
        store.close()
        raise
    return store, credentials


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Provision/revoke approval-only host credentials")
    subcommands = parser.add_subparsers(dest="command", required=True)
    issue = subcommands.add_parser("issue", help="Create a short-lived owner credential")
    issue.add_argument("--data-dir", type=Path, required=True)
    issue.add_argument("--owner", required=True)
    issue.add_argument("--ttl-seconds", type=int, default=3600)
    issue.add_argument("--token-file", type=Path, required=True,
                       help="New 0600 file under an existing 0700 owner-only directory")
    revoke = subcommands.add_parser("revoke", help="Revoke a credential without deleting audit history")
    revoke.add_argument("--data-dir", type=Path, required=True)
    revoke.add_argument("--credential-id", required=True)
    args = parser.parse_args(argv)
    store = None
    try:
        store, credentials = open_credentials(args.data_dir)
        if args.command == "issue":
            grant = credentials.issue(args.owner, ttl_seconds=args.ttl_seconds)
            try:
                write_private_token(args.token_file, grant.token)
            except BaseException:
                # A failed handoff must not leave a silently active new token.
                credentials.revoke(grant.credential_id)
                raise
            result = {
                "status": "issued", "credential_id": grant.credential_id,
                "owner_id": grant.owner_id, "expires_at": grant.expires_at.isoformat(),
                "token_file": str(args.token_file.expanduser().absolute()),
            }
        else:
            credentials.revoke(args.credential_id)
            result = {"status": "revoked", "credential_id": args.credential_id}
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as error:
        code = error.code if isinstance(error, ApprovalError) else "credential_admin_failed"
        print(json.dumps({"status": "failed", "code": code}), file=sys.stderr)
        return 2
    finally:
        if store is not None:
            store.close()


if __name__ == "__main__":
    raise SystemExit(main())
