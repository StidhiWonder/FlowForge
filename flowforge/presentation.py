"""Μοντέλα παρουσίασης ανεξάρτητα από το γραφικό περιβάλλον."""
from copy import deepcopy

from flowforge.models import ValidationError, decode, validate_workflow
from flowforge.paths import resource_path

FIELDS = {
    "set": (("value", "JSON value", True),),
    "template": (("text", "Message / template", False),),
    "select": (("value", "Source (JSON)", True), ("path", "Field path", False)),
    "csv_summary": (("text", "CSV text / reference", False),),
    "assert_equal": (("left", "Left value (JSON)", True), ("right", "Right value (JSON)", True)),
    "delay": (("seconds", "Seconds (JSON number)", True),),
    "http_get": (("endpoint", "Approved endpoint alias", False),),
}
LABELS = {"set": "Set value", "template": "Text template", "select": "Extract field",
          "csv_summary": "CSV summary", "assert_equal": "Validate equality",
          "delay": "Wait", "http_get": "HTTPS request"}
COLORS = {"set": "#60a5fa", "template": "#a78bfa", "select": "#38bdf8",
          "csv_summary": "#2dd4bf", "assert_equal": "#fbbf24", "delay": "#fb923c", "http_get": "#818cf8"}


def reorder(steps, source, target):
    # Η μεταφορά αλλάζει τη σειρά εκτέλεσης, όχι μόνο τη θέση στην οθόνη.
    if not 0 <= source < len(steps) or not 0 <= target < len(steps):
        raise ValidationError("Invalid step position")
    result = list(steps)
    result.insert(target, result.pop(source))
    return result


def make_step(original, identifier, retries, fields):
    result = deepcopy(original)
    result["id"] = identifier
    try:
        count = int(retries)
        if "retries" in original or count != 0:
            result["retries"] = count
    except ValueError as exc:
        raise ValidationError("Retries must be an integer from 0 to 3") from exc
    config = result.setdefault("config", {})
    for key, _, is_json in FIELDS[result["type"]]:
        if key in fields:
            config[key] = decode(fields[key]) if is_json else fields[key]
    return result


def templates():
    return {"Order intake": (decode(resource_path("flowforge/assets/order_demo.json").read_text(encoding="utf-8")),
                             {"customer": "Demo Customer", "amount": 125, "csv": "id,total\n1,125\n2,50"}),
            "CSV quality check": ({"id": "csv-quality", "name": "CSV quality check", "steps": [
                {"id": "summary", "type": "csv_summary", "config": {"text": "{{input.csv}}"}},
                {"id": "check", "type": "assert_equal", "config": {"left": "{{steps.summary.rows}}", "right": "{{input.expected}}"}},
                {"id": "result", "type": "template", "config": {"text": "Validated {{steps.summary.rows}} rows"}}]},
                {"csv": "id,name\n1,Alice\n2,Bob", "expected": 2}),
            "Scheduled reminder": ({"id": "reminder-demo", "name": "Scheduled reminder", "steps": [
                {"id": "wait", "type": "delay", "config": {"seconds": 1}},
                {"id": "message", "type": "template", "config": {"text": "Reminder: {{input.task}}"}}]}, {"task": "Review daily report"}),
            "HTTPS integration": ({"id": "https-demo", "name": "HTTPS integration", "steps": [
                {"id": "fetch", "type": "http_get", "config": {"endpoint": "example"}, "retries": 1}]}, {})}


def load_template(name):
    try:
        body, payload = templates()[name]
    except KeyError as exc:
        raise ValidationError("Unknown template") from exc
    return validate_workflow(body), deepcopy(payload)
