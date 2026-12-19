"""Ingest validation + payload-hash re-computation."""
from __future__ import annotations

import hashlib
import json

SUPPORTED_SCHEMA = {"1"}
VALID_STATUS = {"complete", "partial", "failed"}
MAX_BODY_BYTES = 8 * 1024 * 1024


def compute_payload_hash(record: dict) -> str:
    rec = {k: v for k, v in record.items() if k != "payload_hash"}
    return hashlib.sha256(
        json.dumps(rec, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_run(record: dict) -> list[str]:
    errs: list[str] = []
    if not isinstance(record, dict):
        return ["payload must be a JSON object"]
    if str(record.get("schema_version")) not in SUPPORTED_SCHEMA:
        errs.append(f"unsupported schema_version: {record.get('schema_version')!r}")
    for k in ("suite_version", "runner_version", "started_at", "status"):
        if not record.get(k):
            errs.append(f"missing required field: {k}")
    if record.get("status") not in VALID_STATUS:
        errs.append(f"invalid status: {record.get('status')!r}")
    hw = record.get("hardware") or {}
    if not (hw.get("cpu") or {}).get("model"):
        errs.append("hardware.cpu.model is required")
    if not (record.get("software") or {}).get("backend"):
        errs.append("software.backend is required")
    model = record.get("model") or {}
    if not model.get("name"):
        errs.append("model.name is required")
    cases = record.get("cases")
    if record.get("status") == "complete" and (not isinstance(cases, dict)
                                               or not cases):
        errs.append("complete runs must contain at least one case")
    if isinstance(cases, dict) and len(cases) > 64:
        errs.append("too many cases (max 64)")
    if not record.get("payload_hash"):
        errs.append("payload_hash is required")
    elif record["payload_hash"] != compute_payload_hash(record):
        errs.append("payload_hash does not match content")
    return errs


def slugify(name: str) -> str:
    s = "".join(c.lower() if c.isalnum() else "-" for c in (name or "model"))
    return "-".join(p for p in s.split("-") if p)[:120] or "model"
