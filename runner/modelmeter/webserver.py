"""Local guided tester UI (M4): `modelmeter serve`.

Runs on the machine under test; open http://<that-machine>:8756 from any
browser. Benchmarks execute locally, so hardware attribution is native; the
ingest key never leaves this machine's config.
"""
from __future__ import annotations

import copy
import tempfile
import threading
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import __version__
from .config import DEFAULTS, _merge
from .detect import detect_hardware
from .engine import run_suite
from .openai_client import probe

WEB_DIR = Path(__file__).parent / "web"
CFG_PATH = Path.home() / ".config" / "modelmeter" / "config.toml"


def _api_creds() -> tuple[str | None, str | None]:
    if CFG_PATH.exists():
        try:
            import tomllib
            api = tomllib.loads(CFG_PATH.read_text()).get("api", {})
            return api.get("url"), api.get("key")
        except Exception:
            pass
    return None, None


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.busy = False
        self.log: list[str] = []
        self.status = "idle"          # idle | running | done | failed
        self.record: dict | None = None
        self.error: str | None = None
        self.result_path: Path | None = None


ST = State()


def _log(line: str) -> None:
    with ST.lock:
        ST.log.append(str(line))


class ProbeReq(BaseModel):
    endpoint: str
    api_key: str | None = None


class StartReq(BaseModel):
    endpoint: str
    api_key: str | None = None
    backend: str = "unknown"
    model: dict = {}
    notes: str = ""
    start_script: str | None = None
    suite: str = "full"          # full | quick
    reps: int = 5


class PublishReq(BaseModel):
    url: str
    key: str


def _worker(cfg: dict) -> None:
    try:
        rec = run_suite(cfg, progress=_log)
        outdir = Path("results")
        outdir.mkdir(exist_ok=True)
        name = (rec["model"].get("name") or "model").lower()
        slug = "".join(c if c.isalnum() or c in "-." else "-" for c in name)
        stamp = (rec["started_at"] or "").replace(":", "").replace("-", "")[:15]
        path = outdir / f"{slug}-{stamp}.json"
        path.write_text(__import__("json").dumps(rec, indent=1))
        with ST.lock:
            ST.record = rec
            ST.result_path = path
            ST.status = "failed" if rec["status"] == "failed" else "done"
        _log(f"result saved: {path.resolve()}")
    except Exception as e:  # noqa: BLE001
        with ST.lock:
            ST.status, ST.error = "failed", repr(e)
        _log(f"run crashed: {e!r}")
    finally:
        with ST.lock:
            ST.busy = False


def create_app() -> FastAPI:
    app = FastAPI(title="ModelMeter tester", version=__version__)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/state")
    def state():
        url, _ = _api_creds()
        with ST.lock:
            run = {"busy": ST.busy, "status": ST.status}
        try:
            hw = detect_hardware()
            err = None
        except Exception as e:  # noqa: BLE001
            hw, err = None, str(e)
        return {"hardware": hw, "hardware_error": err, "api_url": url,
                "has_key": _api_creds()[1] is not None,
                "runner_version": __version__, "run": run}

    @app.post("/api/probe")
    def do_probe(q: ProbeReq):
        return probe(q.endpoint, None, q.api_key)

    @app.post("/api/start")
    def start(q: StartReq):
        with ST.lock:
            if ST.busy:
                return JSONResponse({"error": "a run is already in progress"},
                                    status_code=409)
            cfg = _merge(copy.deepcopy(DEFAULTS), {
                "endpoint": q.endpoint, "api_key": q.api_key,
                "backend": q.backend, "model": q.model, "notes": q.notes,
                "suite": {"reps": max(1, min(9, q.reps))},
            })
            if q.suite == "quick":
                cfg["suite"]["prefill"] = [1024, 4096, 8192]
                cfg["suite"]["decode"] = [128]
            script_file = None
            if q.start_script and q.start_script.strip():
                tf = tempfile.NamedTemporaryFile(
                    "w", suffix=".sh", delete=False, prefix="mm-script-")
                tf.write(q.start_script)
                tf.close()
                script_file = tf.name
                cfg["start_script"] = script_file
            ST.busy, ST.status, ST.record, ST.error = True, "running", None, None
            ST.log = [f"run started: {q.model.get('name') or q.endpoint}"]
        threading.Thread(target=_worker, args=(cfg,), daemon=True).start()
        return {"ok": True}

    @app.get("/api/progress")
    def progress(since: int = 0):
        with ST.lock:
            return {"lines": ST.log[since:], "next": since + len(ST.log[since:]),
                    "status": ST.status, "busy": ST.busy, "error": ST.error}

    @app.get("/api/result")
    def result():
        with ST.lock:
            if not ST.record:
                return JSONResponse({"error": "no result yet"}, status_code=404)
            return ST.record

    @app.post("/api/publish")
    def publish(q: PublishReq):
        with ST.lock:
            rec, path = ST.record, ST.result_path
        if not rec:
            return JSONResponse({"error": "no result yet"}, status_code=400)
        key = q.key
        if not key or key == "__saved__":
            key = _api_creds()[1]
        if not key:
            return JSONResponse({"error": "no ingest key"}, status_code=400)
        body = path.read_bytes() if path else __import__("json").dumps(rec)
        try:
            r = httpx.post(q.url.rstrip("/") + "/api/v1/runs", content=body,
                           headers={"Authorization": f"Bearer {key}"},
                           timeout=60)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": f"unreachable: {e}"}, status_code=502)
        if r.status_code == 201:
            return {"ok": True, **r.json()}
        if r.status_code == 409:
            return {"ok": True, "duplicate": True}
        msg = f"HTTP {r.status_code}: {r.text[:300]}"
        if r.status_code == 401:
            msg += " - the ingest key is NOT the website login password"
        return JSONResponse({"error": msg}, status_code=400)

    return app
