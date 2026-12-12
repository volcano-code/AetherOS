#!/usr/bin/env python3
"""Legacy smoke for trusted local Hermes and a loopback fixture only."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.hermes import HermesRuntimeAdapter, HermesRuntimeConfig, ModelRoute  # noqa: E402
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.tasks import TaskOrchestrator  # noqa: E402


async def main() -> int:
    hermes_root = Path(os.environ["AETHEROS_HERMES_ROOT"]).expanduser().resolve()
    hermes_python = Path(
        os.environ.get("AETHEROS_HERMES_PYTHON", sys.executable)
    ).expanduser().absolute()
    route = ModelRoute(
        provider=os.environ["AETHEROS_HERMES_PROVIDER"],
        model=os.environ["AETHEROS_HERMES_MODEL"],
        base_url=os.environ["AETHEROS_HERMES_BASE_URL"],
    )
    db_path = Path(os.environ.get("AETHEROS_DB", "runs/aetheros-phase1-smoke.sqlite")).expanduser()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    config = HermesRuntimeConfig(
        hermes_root=hermes_root,
        python_executable=hermes_python,
        model_routes={"approved-default": route},
        timeout_seconds=float(os.environ.get("AETHEROS_HERMES_TIMEOUT", "180")),
        max_iterations=1,
        max_tokens=128,
    )
    harness = HarnessSpec(
        name="phase1-smoke",
        system_prompt="You are AetherOS running a controlled Hermes integration smoke test. "
                      "Answer the user's task directly and concisely.",
        model_route="approved-default",
    )
    with SQLiteEventStore(db_path) as store:
        orchestrator = TaskOrchestrator(store, HermesRuntimeAdapter(config))
        task = orchestrator.create_task(
            user_id=os.environ.get("AETHEROS_USER_ID", "local-user"),
            goal="Reply with exactly: AETHEROS_HERMES_OK",
            harness=harness,
        )
        result = await orchestrator.execute_task(task.task_id, harness=harness)
        print("task_id:", result.task.task_id)
        print("execution_id:", result.execution_id)
        print("response_digest:", result.response_digest)
        if result.final_response.strip() != "AETHEROS_HERMES_OK":
            print("unexpected fixture response")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
