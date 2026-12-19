"""Headless run configuration (YAML) and defaults."""
from __future__ import annotations

from pathlib import Path

import yaml

DEFAULTS = {
    "endpoint": "http://127.0.0.1:8080/v1",
    "api_key": None,
    "backend": "unknown",
    "remote_endpoint": False,
    "model": {
        "id": None,          # model name passed to the server (optional)
        "name": None,        # display name for publishing
        "family": None,
        "params": None,
        "quantization": None,
        "context_length": None,
        "source_url": None,
    },
    "notes": "",
    "start_script": None,    # path to a file, inlined into the result
    "suite": {
        "prefill": [1024, 4096, 8192, 16384, 32768],
        "decode": [128, 256],
        "reps": 5,
        "warmup": 1,
        "timeout_s": 600,
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | Path) -> dict:
    p = Path(path)
    user = yaml.safe_load(p.read_text()) or {}
    cfg = _merge(DEFAULTS, user)
    if not cfg.get("endpoint"):
        raise ValueError("config: 'endpoint' is required")
    if not cfg["model"].get("name"):
        cfg["model"]["name"] = cfg["model"].get("id") or "unknown-model"
    return cfg
