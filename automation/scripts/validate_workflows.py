#!/usr/bin/env python3
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
WF = BASE / "workflows"

workflow_files = list(WF.rglob("*.json"))
if not workflow_files:
    raise SystemExit("No workflow files found")

required_top = {"name", "nodes", "connections", "active"}
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$")

for path in workflow_files:
    data = json.loads(path.read_text())
    missing = required_top - set(data.keys())
    if missing:
        raise SystemExit(f"{path}: missing keys {missing}")
    if not isinstance(data["nodes"], list):
        raise SystemExit(f"{path}: nodes must be list")
    node_ids = set()
    for node in data["nodes"]:
        for key in ("id", "name", "type", "typeVersion", "position"):
            if key not in node:
                raise SystemExit(f"{path}: node missing {key}")
        node_id = node["id"]
        if not isinstance(node_id, str) or not UUID_RE.match(node_id):
            raise SystemExit(f"{path}: node id must be a UUID string, got {node_id!r}")
        if node_id in node_ids:
            raise SystemExit(f"{path}: duplicate node id {node_id}")
        node_ids.add(node_id)

print("Workflow validation passed.")
