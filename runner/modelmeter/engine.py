"""Benchmark engine — suite v1 (see SPEC.md §5)."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone

from . import SCHEMA_VERSION, SUITE_VERSION, __version__
from .corpus import DECODE_SEED, build_prompt, estimate_tokens
from .detect import detect_hardware, detect_software
from .openai_client import probe, stream_completion
from .sampler import ResourceSampler
from .stats import percentile, summarize

DECODE_STEADY_SKIP = 16


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _r(x, nd=6):
    return round(x, nd) if isinstance(x, float) else x


def _merge_resources(snaps: list[dict]) -> dict:
    """Merge per-rep ResourceSampler.stop() aggregate dicts."""
    if not snaps:
        return {}
    out: dict = {"gpus": {}, "system": {}}
    idxs = set()
    for s in snaps:
        idxs |= set(s.get("gpus", {}).keys())
    for i in sorted(idxs):
        vals = [s["gpus"][i] for s in snaps if i in s.get("gpus", {})]

        def pk(k):
            xs = [v[k] for v in vals if isinstance(v.get(k), (int, float))]
            return max(xs) if xs else None

        def av(k):
            xs = [v[k] for v in vals if isinstance(v.get(k), (int, float))]
            return _r(sum(xs) / len(xs), 2) if xs else None

        g: dict = {}
        for base in ("vram_used", "util_gpu", "power_w", "attributed_rss"):
            g[base + "_peak"] = pk(base + "_peak")
            g[base + "_avg"] = av(base + "_avg")
        g["active"] = any(v.get("active") for v in vals)
        out["gpus"][i] = g
    for k in ("cpu_pct_peak", "ram_used_peak"):
        xs = [s["system"][k] for s in snaps if s.get("system", {}).get(k) is not None]
        if xs:
            out["system"][k] = _r(max(xs), 2)
    for k in ("cpu_pct_avg", "ram_used_avg"):
        xs = [s["system"][k] for s in snaps if s.get("system", {}).get(k) is not None]
        if xs:
            out["system"][k] = _r(sum(xs) / len(xs), 2)
    return out


def _case_params(kind: str, size: int) -> tuple[str, int]:
    if kind == "prefill":
        prompt, _ = build_prompt(size, purpose=f"prefill_{size}")
        return prompt, 1
    return DECODE_SEED, size


def suite_cache_bust(cfg: dict) -> bool:
    return bool(cfg["suite"].get("cache_bust", True))


def run_case(cfg: dict, kind: str, size: int, progress=print,
             mode: str = "completions", salt: str = "") -> dict:
    suite = cfg["suite"]
    endpoint, model, key = cfg["endpoint"], cfg["model"].get("id"), cfg.get("api_key")
    base_prompt, max_tokens = _case_params(kind, size)
    est = estimate_tokens(base_prompt)
    reps_results: list[dict] = []
    snaps: list[dict] = []
    status, error = "ok", None

    for i in range(suite["warmup"] + suite["reps"]):
        # per-rep salt defeats prefix caches on servers that ignore
        # cache_enabled (new llama.cpp builds); +~6 tokens, harmless elsewhere
        prompt = f"mm-{salt}-{kind}{size}-r{i}\n{base_prompt}" \
            if suite.get("cache_bust", True) else base_prompt
        sampler = ResourceSampler()
        sampler.start()
        res = stream_completion(endpoint, model, prompt, max_tokens, key,
                                suite["timeout_s"],
                                disable_cache=suite.get("disable_cache", True),
                                mode=mode)
        snaps.append(sampler.stop())
        if i < suite["warmup"]:
            progress(f"    warmup {'ok' if res.ok else 'FAILED'}")
            if not res.ok:
                error = res.error
        if not res.ok:
            status = "failed" if not reps_results else "partial"
            error = error or res.error
            break

        usage = res.usage or {}
        pt_server = usage.get("prompt_tokens")
        pt = pt_server if isinstance(pt_server, int) and pt_server > 0 else est
        src = "server" if pt is pt_server else "estimate"
        gen_tokens = usage.get("completion_tokens") or len(res.token_times)

        metrics: dict = {
            "prompt_tokens": pt,
            "token_count_source": src,
            "cached_tokens": (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens"),
            "ttft_s": _r(res.ttft_s),
            "prefill_tps": _r(pt / res.ttft_s) if (res.ttft_s and kind == "prefill") else None,
            "gen_tokens": gen_tokens,
            "total_s": _r(res.total_s),
        }
        times = res.token_times
        if kind == "decode" and len(times) >= 2:
            skip = min(DECODE_STEADY_SKIP, len(times) - 2)
            window = times[-1] - times[skip]
            n = len(times) - skip
            steady = n / window if window > 0 else None
            full = (len(times) - 1) / (times[-1] - times[0])
            diffs = [b - a for a, b in zip(times, times[1:])]
            metrics["decode_tps"] = _r(steady or full)
            metrics["decode_tps_all"] = _r(full)
            metrics["itl_p50_s"] = _r(percentile(diffs, 50))
            metrics["itl_p95_s"] = _r(percentile(diffs, 95))
        if kind == "decode" and gen_tokens < max_tokens:
            metrics["eos_truncated"] = True
        reps_results.append(metrics)
        progress(f"    rep {i - suite['warmup'] + 1}/{suite['reps']} "
                 f"ttft={res.ttft_s * 1000:.0f}ms done={res.total_s:.1f}s")

    numeric = [k for k in ("ttft_s", "prefill_tps", "decode_tps", "decode_tps_all",
                           "itl_p50_s", "itl_p95_s", "total_s")
               if any(r.get(k) is not None for r in reps_results)]
    stats = {k: summarize([r[k] for r in reps_results if r.get(k) is not None])
             for k in numeric}
    if status == "ok" and len(reps_results) < suite["reps"]:
        status = "partial"

    return {
        "kind": kind,
        "size": size,
        "prompt_est_tokens": est,
        "max_tokens": max_tokens,
        "reps_measured": len(reps_results),
        "reps": reps_results,
        "stats": stats,
        "resources": _merge_resources(snaps[len(snaps) - len(reps_results):]
                                      if len(reps_results) else snaps),
        "status": status,
        "error": error,
    }


def run_suite(cfg: dict, progress=print) -> dict:
    started = _now()
    t0 = time.time()
    progress("detecting hardware...")
    hardware = detect_hardware()
    progress("probing endpoint...")
    caps = probe(cfg["endpoint"], cfg["model"].get("id"), cfg.get("api_key"))
    for k in ("reachable", "api", "streaming", "usage_stats", "version",
              "probe_error"):
        if k in caps:
            progress(f"    {k}: {caps[k]}")
    status = "complete" if caps.get("streaming") else "failed"
    mode = caps.get("api") or "completions"

    cases: dict = {}
    if status != "failed":
        plan = [("prefill", n) for n in cfg["suite"]["prefill"]] + \
               [("decode", n) for n in cfg["suite"]["decode"]]
        for kind, size in plan:
            progress(f"  {kind}_{size}")
            cases[f"{kind}_{size}"] = run_case(cfg, kind, size, progress,
                                               mode=mode, salt=started)
        done = [c["status"] for c in cases.values()]
        if "failed" in done and all(d == "failed" for d in done):
            status = "failed"
        elif any(d != "ok" for d in done):
            status = "partial"

    backend_ver = None
    if isinstance(caps.get("version"), dict):
        backend_ver = str(caps["version"].get("version")
                          or caps["version"].get("build"))
    software = detect_software(backend=cfg["backend"], backend_version=backend_ver)
    software["endpoint_caps"] = {k: caps.get(k) for k in
                                 ("streaming", "usage_stats")}

    active = sorted({i for c in cases.values()
                     for i, g in (c.get("resources", {}).get("gpus") or {}).items()
                     if g.get("active")})

    start_script = None
    if cfg.get("start_script"):
        from pathlib import Path
        try:
            start_script = Path(cfg["start_script"]).read_text()
        except Exception as e:  # noqa: BLE001
            progress(f"    warning: start_script unreadable: {e}")

    record = {
        "schema_version": SCHEMA_VERSION,
        "suite_version": SUITE_VERSION,
        "runner_version": __version__,
        "started_at": started,
        "finished_at": _now(),
        "duration_s": round(time.time() - t0, 1),
        "status": status,
        "hardware": hardware,
        "software": software,
        "model": cfg["model"],
        "endpoint": {"url": cfg["endpoint"], "remote": cfg["remote_endpoint"],
                     "probed_model": caps.get("probed_model")},
        "test_config": {**{k: v for k, v in cfg["suite"].items()},
                        "api": mode, "cache_bust": suite_cache_bust(cfg)},
        "cases": cases,
        "active_gpus": active,
        "notes": cfg.get("notes", ""),
        "start_script": start_script,
        "submitter": None,
    }
    if not start_script:
        from .server_proc import is_local_endpoint, listener_cmdline
        if is_local_endpoint(cfg["endpoint"]):
            cmd = listener_cmdline(cfg["endpoint"])
            if cmd:
                record["endpoint"]["server_cmdline"] = cmd
    record["payload_hash"] = hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return record
