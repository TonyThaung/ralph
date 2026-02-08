#!/usr/bin/env python3
import json
import sys
from pathlib import Path

try:
    from jsonschema import Draft7Validator
except Exception:
    print("Missing dependency jsonschema. Install with: pip install -r automation/scripts/requirements.txt")
    raise SystemExit(1)

BASE = Path(__file__).resolve().parents[1]
SCHEMAS = BASE / "schemas"
TEMPLATES = BASE / "templates"

schema_files = list(SCHEMAS.glob("*.json"))
if not schema_files:
    print("No schema files found")
    raise SystemExit(1)

for path in schema_files:
    schema = json.loads(path.read_text())
    Draft7Validator.check_schema(schema)

samples = [
    ("onboarding.schema.json", "sample_onboarding_payload.json"),
    ("event.schema.json", "sample_event_internal.json"),
    ("event.schema.json", "sample_event_external.json"),
    ("adapter_payload.schema.json", "sample_adapter_payload.json"),
]

for schema_name, sample_name in samples:
    schema = json.loads((SCHEMAS / schema_name).read_text())
    sample_path = TEMPLATES / sample_name
    if sample_path.exists():
        data = json.loads(sample_path.read_text())
        Draft7Validator(schema).validate(data)

registry_task = json.loads((TEMPLATES / "task_keys.json").read_text())
registry_access = json.loads((TEMPLATES / "access_item_keys.json").read_text())

valid_task_keys = {item["task_key"] for item in registry_task}
valid_access_keys = {item["item_key"] for item in registry_access}

for path in TEMPLATES.glob("*.json"):
    data = json.loads(path.read_text())
    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "task_key" and v not in valid_task_keys:
                    raise SystemExit(f"Unknown task_key {v} in {path.name}")
                if k == "item_key" and v not in valid_access_keys:
                    raise SystemExit(f"Unknown item_key {v} in {path.name}")
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)
    walk(data)

print("Schema validation passed.")
