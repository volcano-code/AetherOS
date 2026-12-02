"""Private atomic persistence for workspace review artifacts (plaintext; use encrypted storage)."""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
import os
import stat
from pathlib import Path
from uuid import UUID
from aetheros.effects.gateway import DispatchScope, PreparedDispatch, ToolIdentity, content_digest
from aetheros.ledger.models import canonical_json
from aetheros.workspaces.files import WorkspaceEdit, WorkspacePreview

LIMIT = 128 * 1024

class WorkspaceReviewArtifactError(RuntimeError):
    """Unsafe, corrupt, missing, or conflicting review artifact."""

class WorkspaceReviewStore:
    """Stores one immutable, content-digested review per effect ID."""
    def __init__(self, root):
        path = Path(root).expanduser().absolute()
        if ".." in path.parts: raise ValueError("review root cannot contain traversal")
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path != path.resolve(strict=True) or not stat.S_ISDIR(path.lstat().st_mode):
            raise WorkspaceReviewArtifactError("review root must be a real non-symlink directory")
        os.chmod(path, 0o700)
        self.root = path

    @staticmethod
    def _name(effect_id):
        try: value = UUID(effect_id)
        except (ValueError, TypeError, AttributeError): raise ValueError("effect_id must be a UUID") from None
        if str(value) != effect_id: raise ValueError("effect_id must be canonical")
        return effect_id + ".json"

    @staticmethod
    def _encode(proposal):
        action, preview = proposal.action, proposal.preview
        payload = {
            "version": 1, "effect_id": action.effect_id, "action_digest": action.action_digest,
            "scope": asdict(action.scope), "tool": asdict(action.tool),
            "arguments": action.copy_arguments(), "expires_at": action.expires_at.isoformat(),
            "preview": {"edit": preview.edit.to_dict(), "unified_diff": preview.unified_diff,
                "before_digest": preview.before_digest, "after_digest": preview.after_digest,
                "workspace_digest": preview.workspace_digest},
        }
        raw = (canonical_json({"payload": payload, "payload_digest": content_digest(payload)}) + "\n").encode()
        if len(raw) > LIMIT: raise WorkspaceReviewArtifactError("review artifact exceeds 128 KiB")
        return raw

    def _read(self, path):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
                raise WorkspaceReviewArtifactError("artifact file type or permissions are unsafe")
            if info.st_size > LIMIT: raise WorkspaceReviewArtifactError("artifact exceeds size limit")
            chunks, remaining = [], LIMIT + 1
            while remaining:
                chunk = os.read(fd, min(8192, remaining))
                if not chunk: break
                chunks.append(chunk); remaining -= len(chunk)
            raw = b"".join(chunks)
            if len(raw) > LIMIT: raise WorkspaceReviewArtifactError("artifact exceeds size limit")
            return raw
        finally: os.close(fd)

    def save(self, proposal):
        name, raw = self._name(proposal.action.effect_id), self._encode(proposal)
        dest, temp = self.root / name, self.root / (".tmp-" + name)
        if dest.exists():
            if self._read(dest) != raw: raise WorkspaceReviewArtifactError("effect ID already has another artifact")
            return hashlib.sha256(raw).hexdigest()
        fd = None
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            view = memoryview(raw)
            while view:
                n = os.write(fd, view)
                if n <= 0: raise OSError("artifact write made no progress")
                view = view[n:]
            os.fsync(fd); os.close(fd); fd = None
            try: os.link(temp, dest, follow_symlinks=False)
            except FileExistsError:
                if self._read(dest) != raw: raise WorkspaceReviewArtifactError("artifact collision")
            os.unlink(temp)
            dfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try: os.fsync(dfd)
            finally: os.close(dfd)
        except Exception:
            if fd is not None: os.close(fd)
            try: temp.unlink()
            except OSError: pass
            raise
        return hashlib.sha256(raw).hexdigest()

    def load(self, effect_id):
        from aetheros.tasks.workspace import WorkspaceTaskProposal
        try:
            raw = self._read(self.root / self._name(effect_id))
            env = json.loads(raw.decode("utf-8"))
            if not isinstance(env, dict) or set(env) != {"payload", "payload_digest"}: raise ValueError()
            p = env["payload"]
            if not isinstance(p, dict) or env["payload_digest"] != content_digest(p): raise ValueError()
            if p.get("version") != 1 or p.get("effect_id") != effect_id: raise ValueError()
            action = PreparedDispatch(effect_id, DispatchScope(**p["scope"]), ToolIdentity(**p["tool"]),
                p["arguments"], datetime.fromisoformat(p["expires_at"]))
            if action.action_digest != p["action_digest"]: raise ValueError()
            v = p["preview"]; edit = WorkspaceEdit.from_dict(v["edit"])
            preview = WorkspacePreview(edit, v["unified_diff"], v["before_digest"], v["after_digest"], v["workspace_digest"])
            if (preview.before_digest != edit.expected_sha256
                or preview.after_digest != hashlib.sha256(edit.replacement.encode()).hexdigest()
                or preview.workspace_digest != action.arguments["workspace_digest"]): raise ValueError()
            return WorkspaceTaskProposal(action, preview)
        except FileNotFoundError: raise WorkspaceReviewArtifactError("review artifact is missing") from None
        except WorkspaceReviewArtifactError: raise
        except Exception: raise WorkspaceReviewArtifactError("review artifact integrity/schema validation failed") from None

    def digest(self, effect_id):
        return hashlib.sha256(self._read(self.root / self._name(effect_id))).hexdigest()
