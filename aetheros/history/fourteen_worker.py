"""Container entry point for one digest-bound local model."""

import sys

if __name__ == "__main__":
    sys.path.insert(0, "/opt")
    import pinned_qwen
    import session_worker

    name, pin, arm = sys.argv[1:]
    session_worker.PROFILES = {arm: (name, pin)}
    session_worker.serve(pinned_qwen, arm)
