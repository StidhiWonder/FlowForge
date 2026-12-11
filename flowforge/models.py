import json
import re
from typing import Any

KINDS = {"set", "template", "select", "csv_summary", "assert_equal", "delay", "http_get"}
NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_BYTES = 262_144


class ValidationError(ValueError):
    pass


def encode(value: Any) -> str:
    try:
        result = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValidationError("Invalid JSON value") from exc
    if len(result.encode("utf-8")) > MAX_BYTES:
        raise ValidationError("JSON exceeds 256 KiB")
    return result


def decode(value: str) -> Any:
    try:
        return json.loads(value)
    except (ValueError, RecursionError) as exc:
        raise ValidationError("Invalid JSON") from exc


def validate_id(value: str) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValidationError("ID must contain 1–64 letters, digits, underscores or hyphens")
    return value


def validate_workflow(workflow: dict) -> dict:
    encode(workflow)
    if not isinstance(workflow, dict) or set(workflow) - {"id", "name", "steps"}:
        raise ValidationError("Workflow requires id, name and steps")
    validate_id(workflow.get("id"))
    name = workflow.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValidationError("Name must contain 1–100 characters")
    steps = workflow.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 25:
        raise ValidationError("A workflow needs 1–25 steps")
    seen = set()
    for step in steps:
        if not isinstance(step, dict) or set(step) - {"id", "type", "config", "retries"}:
            raise ValidationError("Invalid step fields")
        key = validate_id(step.get("id"))
        if key in seen:
            raise ValidationError("Duplicate step ID")
        seen.add(key)
        kind = step.get("type")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValidationError("Unknown step type")
        if not isinstance(step.get("config", {}), dict):
            raise ValidationError("Step config must be an object")
        retries = step.get("retries", 0)
        if type(retries) is not int or not 0 <= retries <= 3:
            raise ValidationError("Retries must be an integer from 0 to 3")
    return decode(encode(workflow))
