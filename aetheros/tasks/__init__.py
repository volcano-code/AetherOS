"""Task identity, state transitions, and ledger-backed orchestration."""

from importlib import import_module

from .models import Task, TaskState, transition

__all__ = [
    "Task", "TaskExecutionError", "TaskExecutionResult", "TaskExecutionUnknown",
    "TaskNotFoundError", "TaskOrchestrator", "TaskState", "transition",
]


def __getattr__(name: str):
    # Ledger projections depend on task models. Importing the orchestrator while
    # that ledger package is still initializing would create an import cycle.
    if name in __all__ and name not in {"Task", "TaskState", "transition"}:
        value = getattr(import_module(".orchestrator", __name__), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
