#!/usr/bin/env python3
"""Validate minimal packaging metadata and emit a runtime dependency manifest."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "pyproject.toml"
OUTPUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "artifacts" / "runtime-dependencies.json"

data = tomllib.loads(PROJECT.read_text(encoding="utf-8"))
project = data.get("project", {})
required = ("name", "version", "requires-python", "license")
missing = [key for key in required if key not in project]
if missing:
    raise SystemExit(f"Missing required [project] metadata: {', '.join(missing)}")

dependencies = project.get("dependencies", [])
if not isinstance(dependencies, list):
    raise SystemExit("[project].dependencies must be an array")

optional = project.get("optional-dependencies", {})
if not isinstance(optional, dict) or not all(
    isinstance(name, str) and isinstance(values, list)
    and all(isinstance(value, str) for value in values)
    for name, values in optional.items()
):
    raise SystemExit("[project].optional-dependencies must contain dependency arrays")

manifest = {
    "project": project["name"],
    "version": project["version"],
    "requires_python": project["requires-python"],
    "license": project["license"],
    "runtime_dependencies": sorted(dependencies),
    "runtime_dependency_count": len(dependencies),
    "optional_runtime_dependencies": {name: sorted(values) for name, values in optional.items()},
}
OUTPUT.parent.mkdir(parents=True, exist_ok=True)
OUTPUT.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(json.dumps(manifest, indent=2, sort_keys=True))
