"""ModelMeter ingest + read API (FastAPI)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import auth as authmod
from .db import (BASE, CaseResult, Machine, Model, Run, RunComment, Session,
                 engine_from_env)
from .validate import MAX_BODY_BYTES, compute_payload_hash, slugify, validate_run

app = FastAPI(title="modelmeter-api", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])

ENGINED = False


def _ensure_db():
    global ENGINED
    eng = engine_from_env()
    if not ENGINED:
        BASE.metadata.create_all(eng)
        ENGINED = True
    Session.configure(bind=eng)
    return eng


def _keys() -> dict[str, str]:
    out = {}
    for pair in os.environ.get("MM_KEYS", "").split(","):
        if ":" in pair:
            name, secret = pair.split(":", 1)
            out[secret.strip()] = name.strip()
    return out


def require_key(authorization: str = Header(default="")) -> str:
    keys = _keys()
    if not keys:
        raise HTTPException(503, "ingest not configured (MM_KEYS empty)")
    tok = authorization.removeprefix("Bearer ").strip()
    if tok not in keys:
        raise HTTPException(401, "invalid or missing API key")
    return keys[tok]


def resolve_author(request: Request) -> str:
    """Author for write endpoints: site session user, or Bearer ingest key."""
    user = getattr(request.state, "user", None)
    if user:
        return user
    return require_key(request.headers.get("authorization", ""))


def _machine_fingerprint(hw: dict) -> str:
    return hashlib.sha256(
        json.dumps(hw, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:32]


def _gpu_summary(hw: dict) -> str:
    gpus = hw.get("gpus") or []
    if not gpus:
        return "CPU only"
    from collections import Counter
    cnt = Counter(f"{g.get('model')} {int(g.get('vram_total_bytes') or 0) // 2**30}G"
                  for g in gpus)
    return " + ".join(f"{n}x {m}" if n > 1 else m for m, n in cnt.items())


def _case_rows(case: dict, name: str) -> CaseResult:
    st = case.get("stats") or {}

    def med(key):
        v = (st.get(key) or {}).get("median")
        return float(v) if isinstance(v, (int, float)) else None

    res = case.get("resources") or {}
    vram = [g.get("vram_used_peak") for g in (res.get("gpus") or {}).values()
            if g.get("vram_used_peak")]
    pw = [g.get("power_w_avg") for g in (res.get("gpus") or {}).values()
          if g.get("active") and g.get("power_w_avg")]
    ttft = med("ttft_s")
    itl = med("itl_p95_s")
    reps = case.get("reps") or [{}]
    return CaseResult(
        case_name=name,
        kind=case.get("kind"),
        size=case.get("size"),
        prompt_tokens=(reps[0] or {}).get("prompt_tokens"),
        prefill_med=med("prefill_tps"),
        prefill_sd=(st.get("prefill_tps") or {}).get("stdev"),
        ttft_med_ms=round(ttft * 1000, 1) if ttft else None,
        decode_med=med("decode_tps"),
        decode_sd=(st.get("decode_tps") or {}).get("stdev"),
        itl_p95_ms=round(itl * 1000, 1) if itl else None,
        vram_peak_bytes=max(vram) if vram else None,
        power_avg_w=sum(pw) / len(pw) if pw else None,
        cpu_avg=(res.get("system") or {}).get("cpu_pct_avg"),
        status=case.get("status"),
    )


@app.post("/api/v1/runs", status_code=201)
async def ingest_run(request: Request, submitter: str = Depends(require_key)):
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(413, "payload too large")
    try:
        record = json.loads(body)
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"invalid JSON: {e}")
    errs = validate_run(record)
    if errs:
        raise HTTPException(422, detail=errs)

    _ensure_db()
    with Session() as s:
        fp = _machine_fingerprint(record["hardware"])
        machine = s.scalar(select(Machine).where(Machine.fingerprint == fp))
        if not machine:
            machine = Machine(
                fingerprint=fp,
                cpu_model=(record["hardware"].get("cpu") or {}).get("model"),
                ram_bytes=(record["hardware"].get("cpu") or {}).get("ram_bytes"),
                gpu_summary=_gpu_summary(record["hardware"]),
                hw=record["hardware"],
            )
            s.add(machine)
            s.flush()

        mrec = record["model"]
        slug = slugify(mrec.get("name") or mrec.get("id") or "model")
        model = s.scalar(select(Model).where(Model.slug == slug))
        if not model:
            model = Model(slug=slug, name=mrec.get("name") or slug,
                          family=mrec.get("family"), params=mrec.get("params"),
                          quantization=mrec.get("quantization"),
                          context_length=mrec.get("context_length"),
                          source_url=mrec.get("source_url"))
            s.add(model)
            s.flush()

        run = Run(
            payload_hash=record["payload_hash"], machine_id=machine.id,
            model_id=model.id, submitter=submitter, status=record["status"],
            suite_version=record["suite_version"],
            runner_version=record["runner_version"],
            backend=(record["software"] or {}).get("backend"),
            backend_version=(record["software"] or {}).get("backend_version"),
            started_at=record.get("started_at"),
            finished_at=record.get("finished_at"),
            notes=record.get("notes"), start_script=record.get("start_script"),
            server_cmdline=(record.get("endpoint") or {}).get("server_cmdline"),
            raw=record,
            cases=[_case_rows(c, n) for n, c in (record.get("cases") or {}).items()],
        )
        s.add(run)
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            raise HTTPException(409, "duplicate payload (payload_hash exists)")
        return {"id": run.id, "status": "accepted", "model": model.slug,
                "machine": machine.id}


# ---------------- read API ----------------

def _summary_fields():
    return [
        Run.id.label("run_id"), Run.status, Run.backend, Run.started_at,
        Run.submitter, Run.suite_version,
        Model.slug, Model.name, Model.params, Model.quantization,
        Machine.id.label("machine_id"), Machine.cpu_model, Machine.gpu_summary,
    ]


def _latest_complete(s):
    subq = (select(func.max(Run.id).label("rid"))
            .where(Run.status == "complete")
            .group_by(Run.model_id, Run.machine_id).subquery())
    return select(Run).where(Run.id.in_(select(subq.c.rid)))


def _case_map(s, run_ids: list[int]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for c in s.scalars(select(CaseResult).where(CaseResult.run_id.in_(run_ids))):
        out.setdefault(c.run_id, {})[c.case_name] = {
            "kind": c.kind, "size": c.size, "prefill_med": c.prefill_med,
            "prefill_sd": c.prefill_sd, "ttft_med_ms": c.ttft_med_ms,
            "decode_med": c.decode_med, "decode_sd": c.decode_sd,
            "itl_p95_ms": c.itl_p95_ms, "vram_peak_bytes": c.vram_peak_bytes,
            "power_avg_w": c.power_avg_w, "cpu_avg": c.cpu_avg,
        }
    return out


@app.get("/api/v1/models")
def list_models():
    _ensure_db()
    with Session() as s:
        runs = list(s.scalars(_latest_complete(s).order_by(Run.id)))
        by_model: dict[int, list[Run]] = {}
        for r in runs:
            by_model.setdefault(r.model_id, []).append(r)
        n_runs = dict(s.execute(
            select(Run.model_id, func.count()).group_by(Run.model_id)).all())
        out = []
        for mid, rs in by_model.items():
            case_map = _case_map(s, [r.id for r in rs])
            for r in rs:
                cs = case_map.get(r.id, {})
                pf = cs.get("prefill_4096") or {}
                decs = [c for c in cs.values() if c["kind"] == "decode"]
                dec = max(decs, key=lambda c: c["size"] or 0) if decs else {}
                out.append({
                    "slug": r.model.slug, "name": r.model.name,
                    "params": r.model.params, "quantization": r.model.quantization,
                    "machine_id": r.machine_id, "cpu": r.machine.cpu_model,
                    "gpus": r.machine.gpu_summary, "backend": r.backend,
                    "prefill_4k_tps": pf.get("prefill_med"),
                    "decode_tps": dec.get("decode_med"),
                    "ttft_ms": dec.get("ttft_med_ms"),
                    "vram_peak_bytes": max((c["vram_peak_bytes"] or 0
                                            for c in cs.values()), default=None) or None,
                    "run_id": r.id, "started_at": r.started_at,
                    "total_runs": n_runs.get(mid, 0),
                })
        return {"models": out}


@app.get("/api/v1/models/{slug}")
def model_detail(slug: str):
    _ensure_db()
    with Session() as s:
        model = s.scalar(select(Model).where(Model.slug == slug))
        if not model:
            raise HTTPException(404, "unknown model")
        runs = list(s.scalars(select(Run).where(Run.model_id == model.id)
                              .order_by(Run.id.desc())))
        case_map = _case_map(s, [r.id for r in runs])
        comments = _comments_of(s, [r.id for r in runs])
        return {
            "model": {"slug": model.slug, "name": model.name,
                      "family": model.family, "params": model.params,
                      "quantization": model.quantization,
                      "context_length": model.context_length,
                      "source_url": model.source_url},
            "runs": [{
                "id": r.id, "machine_id": r.machine_id,
                "machine": r.machine.gpu_summary, "cpu": r.machine.cpu_model,
                "status": r.status, "backend": r.backend,
                "backend_version": r.backend_version,
                "started_at": r.started_at, "suite": r.suite_version,
                "notes": r.notes, "server_cmdline": r.server_cmdline,
                "start_script": r.start_script,
                "comments": comments.get(r.id, []),
                "cases": case_map.get(r.id, {}),
            } for r in runs],
        }


@app.get("/api/v1/runs/{run_id}")
def run_detail(run_id: int):
    _ensure_db()
    with Session() as s:
        run = s.get(Run, run_id)
        if not run:
            raise HTTPException(404, "unknown run")
        raw = dict(run.raw)
        raw["comments"] = _comments_of(s, [run_id]).get(run_id, [])
        return raw


def _comments_of(s, run_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    if not run_ids:
        return out
    for c in s.scalars(select(RunComment).where(RunComment.run_id.in_(run_ids))
                       .order_by(RunComment.id)):
        out.setdefault(c.run_id, []).append({
            "id": c.id, "author": c.author, "text": c.text,
            "created_at": str(c.created_at),
        })
    return out


@app.post("/api/v1/runs/{run_id}/comments", status_code=201)
async def add_comment(run_id: int, request: Request,
                      submitter: str = Depends(resolve_author)):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "json body required")
    text = (body or {}).get("text", "").strip()
    if not text:
        raise HTTPException(422, "comment text is required")
    if len(text) > 20000:
        raise HTTPException(422, "comment too long (max 20000 chars)")
    _ensure_db()
    with Session() as s:
        if not s.get(Run, run_id):
            raise HTTPException(404, "unknown run")
        c = RunComment(run_id=run_id, author=submitter, text=text)
        s.add(c)
        s.commit()
        return {"id": c.id, "run": run_id, "author": submitter}


@app.delete("/api/v1/runs/{run_id}/comments/{comment_id}", status_code=204)
def del_comment(run_id: int, comment_id: int, request: Request,
                submitter: str = Depends(resolve_author)):
    _ensure_db()
    with Session() as s:
        c = s.get(RunComment, comment_id)
        if not c or c.run_id != run_id:
            raise HTTPException(404, "unknown comment")
        s.delete(c)
        s.commit()


def format_cmdline(cmd: str) -> str:
    """Render a captured cmdline as a readable bash script."""
    import shlex
    try:
        toks = shlex.split(cmd)
    except ValueError:
        toks = cmd.split()
    if not toks:
        return cmd
    lines: list[list[str]] = [[toks[0]]]
    for t in toks[1:]:
        if t.startswith("-"):
            lines.append([t])
        else:
            lines[-1].append(t)
    return " \\\n  ".join(" ".join(l) for l in lines)


@app.get("/api/v1/runs/{run_id}/script")
def run_script(run_id: int):
    _ensure_db()
    with Session() as s:
        run = s.get(Run, run_id)
        if not run:
            raise HTTPException(404, "unknown run")
        if run.start_script:
            body = run.start_script
        elif run.server_cmdline:
            body = ("#!/usr/bin/env bash\n"
                    "# How this model was served (recorded by ModelMeter)\n\n"
                    + format_cmdline(run.server_cmdline) + "\n")
        else:
            raise HTTPException(404, "no start script or cmdline recorded")
        slug = run.model.slug if run.model else "run"
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(
        body, media_type="text/x-shellscript",
        headers={"Content-Disposition":
                 f'attachment; filename="{slug}-run{run_id}.sh"'})


@app.get("/api/v1/runs")
def list_runs(model: str | None = None, machine: int | None = None):
    _ensure_db()
    with Session() as s:
        q = select(Run).order_by(Run.id.desc()).limit(200)
        if model:
            mm = s.scalar(select(Model).where(Model.slug == slugify(model)))
            if not mm:
                return {"runs": []}
            q = q.where(Run.model_id == mm.id)
        if machine:
            q = q.where(Run.machine_id == machine)
        return {"runs": [{
            "id": r.id, "model": r.model.slug, "machine_id": r.machine_id,
            "status": r.status, "backend": r.backend, "submitter": r.submitter,
            "started_at": r.started_at,
        } for r in s.scalars(q)]}


@app.get("/api/v1/machines")
def list_machines():
    _ensure_db()
    with Session() as s:
        return {"machines": [{
            "id": m.id, "cpu": m.cpu_model, "ram_bytes": m.ram_bytes,
            "gpus": m.gpu_summary, "first_seen": str(m.first_seen), "hw": m.hw,
        } for m in s.scalars(select(Machine).order_by(Machine.id))]}


@app.get("/api/v1/compare")
def compare(models: str, hardware: str = "matched"):
    slugs = list(dict.fromkeys(slugify(x) for x in models.split(",") if x.strip()))
    if not 1 <= len(slugs) <= 5:
        raise HTTPException(400, "provide 2-5 comma-separated model slugs")
    _ensure_db()
    with Session() as s:
        per_machine: dict[int, dict] = {}
        found = 0
        for slug in slugs:
            m = s.scalar(select(Model).where(Model.slug == slug))
            if not m:
                raise HTTPException(404, f"unknown model: {slug}")
            found += 1
            runs = list(s.scalars(
                _latest_complete(s).where(Run.model_id == m.id)))
            if not runs:
                continue
            case_map = _case_map(s, [r.id for r in runs])
            for r in runs:
                per_machine.setdefault(r.machine_id, {})[slug] = {
                    "run_id": r.id, "backend": r.backend,
                    "started_at": r.started_at, "cases": case_map.get(r.id, {}),
                }
        machines = []
        for mid, entry in per_machine.items():
            complete = len(entry) == len(slugs)
            if hardware == "matched" and not complete:
                continue
            mac = s.get(Machine, mid)
            machines.append({
                "machine_id": mid, "cpu": mac.cpu_model, "gpus": mac.gpu_summary,
                "hw": mac.hw, "matched": complete, "data": entry,
            })
        return {"models": slugs, "hardware_filter": hardware, "machines": machines}


@app.get("/healthz")
def healthz():
    _ensure_db()
    with Session() as s:
        return {"ok": True, "runs": s.scalar(select(func.count(Run.id)))}


@app.get("/api/v1/me")
def whoami(request: Request):
    return {"user": getattr(request.state, "user", None)}


# session login gate for the site (no-op unless MM_USERS is set); installed
# before the static mount so /login is not swallowed by it
authmod.install(app)


# static site (mounted last so /api wins)
static_dir = os.environ.get("MM_STATIC_DIR") or str(
    Path(__file__).resolve().parent.parent / "static")
if Path(static_dir).is_dir():
    index = Path(static_dir) / "index.html"

    @app.get("/", include_in_schema=False)
    def root():
        return FileResponse(index) if index.exists() else JSONResponse(
            {"service": "modelmeter-api"})

    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
