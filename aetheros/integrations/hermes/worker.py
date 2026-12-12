"""Standalone, no-tool bridge to the public Hermes AIAgent facade.

Read a bounded host request on stdin. Only protocol events go to stdout.
A result is provisional until close() and process shutdown both succeed.
"""

from __future__ import annotations

from contextlib import redirect_stdout
import json
from pathlib import Path
import re
import sys

MAX_REQUEST_BYTES = 256 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
SESSION_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,256}")


def _emit(stream, event: dict) -> None:
    stream.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
    stream.flush()


def _check_agent(agent, request: dict) -> None:
    # No implicit model resolution, fallback route or expanded tool surface.
    if (
        agent.provider != request["provider"]
        or agent.model != request["model"]
        or agent.base_url.rstrip("/") != request["base_url"].rstrip("/")
        or agent.tools != []
    ):
        raise ValueError("runtime configuration mismatch")


def _run(request: dict, protocol_stdout) -> dict:
    from run_agent import AIAgent

    agent = AIAgent(
        provider=request["provider"],
        model=request["model"],
        base_url=request["base_url"],
        api_key=request.get("api_key", "aetheros-placeholder"),
        user_id=request["user_id"],
        max_iterations=request["max_iterations"],
        max_tokens=request.get("max_tokens"),
        quiet_mode=True,
        save_trajectories=False,
        enabled_toolsets=[],
        disabled_toolsets=[],
        ephemeral_system_prompt=request.get("system_prompt") or None,
        skip_context_files=True,
        load_soul_identity=False,
        skip_memory=True,
        skip_background_review=True,
    )
    try:
        _check_agent(agent, request)
        session_id = agent.session_id
        if not isinstance(session_id, str) or not SESSION_PATTERN.fullmatch(session_id):
            raise ValueError("invalid session_id")
        _emit(protocol_stdout, {"type": "session_started", "session_id": session_id})
        event = {
            "type": "result",
            "session_id": session_id,
            "final_response": "",
            "failed": False,
            "interrupted": False,
            "provider": agent.provider,
            "model": agent.model,
            "base_url": request["base_url"],
        }
        if request.get("init_only") is True:
            return event

        result = agent.run_conversation(request["goal"], task_id=request["execution_id"])
        _check_agent(agent, request)
        if (
            not isinstance(result, dict)
            or session_id != agent.session_id
            or any(result.get(key) != event[key] for key in ("session_id", "model", "provider"))
            or result.get("base_url") != agent.base_url
            or type(result.get("failed")) is not bool
            or type(result.get("interrupted")) is not bool
            or result.get("partial") is not False
            or type(result.get("completed")) is not bool
            or not (result["completed"] or result["failed"] or result["interrupted"])
            or type(result.get("api_calls")) is not int
            or not 1 <= result["api_calls"] <= request["max_iterations"]
        ):
            raise ValueError("incomplete or uncorrelated turn result")
        response = result.get("final_response")
        if not isinstance(response, str) or len(response.encode("utf-8")) > MAX_RESPONSE_BYTES:
            raise ValueError("invalid or oversized final response")
        event.update(final_response=response, failed=result["failed"], interrupted=result["interrupted"])
        return event
    finally:
        # Never publish a successful result while cleanup is still pending.
        agent.close()


def main() -> int:
    protocol_stdout = sys.stdout
    started = False
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ValueError("oversized request")
        request = json.loads(raw.decode("utf-8"))
        hermes_root = Path.cwd()
        if not (hermes_root / "run_agent.py").is_file():
            raise ValueError("invalid checkout")
        sys.path.insert(0, str(hermes_root))
        with redirect_stdout(sys.stderr):
            # Even initialization may trigger side effects in the runtime.
            started = True
            event = _run(request, protocol_stdout)
        _emit(protocol_stdout, event)
        return 0
    except Exception:
        # Exception text and tracebacks can contain prompts or credentials.
        _emit(protocol_stdout, {
            "type": "error",
            "error_type": "RuntimeFailure" if started else "InvalidRequest",
            "outcome_unknown": started,
        })
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
