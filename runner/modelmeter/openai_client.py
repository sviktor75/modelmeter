"""Minimal OpenAI-compatible client with precise streaming timings."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import httpx


@dataclass
class StreamResult:
    ok: bool = False
    error: str | None = None
    total_s: float = 0.0
    ttft_s: float | None = None
    token_times: list[float] = field(default_factory=list)  # perf offsets, seconds
    gen_chars: int = 0
    gen_sample: str = ""
    usage: dict | None = None


def completions_url(endpoint: str, mode: str = "completions") -> str:
    e = endpoint.rstrip("/")
    if not e.endswith("/v1"):
        e = e + "/v1"
    return e + ("/chat/completions" if mode == "chat" else "/completions")


def _headers(api_key: str | None) -> dict:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def stream_completion(
    endpoint: str,
    model: str | None,
    prompt: str,
    max_tokens: int,
    api_key: str | None = None,
    timeout_s: float = 600.0,
    disable_cache: bool = True,
    mode: str = "completions",
) -> StreamResult:
    res = StreamResult()
    if mode == "chat":
        payload = {"messages": [{"role": "user", "content": prompt}]}
    else:
        payload = {"prompt": prompt}
    payload.update({
        "max_tokens": max_tokens,
        "stream": True,
        "temperature": 0,
        "ignore_eos": True,
        "stream_options": {"include_usage": True},
    })
    if disable_cache:
        # llama.cpp honors cache_enabled; other servers ignore unknown fields
        payload["cache_enabled"] = False
        payload["cache_prompt"] = False
    if model:
        payload["model"] = model
    t0 = time.perf_counter()
    try:
        to = httpx.Timeout(connect=10, read=timeout_s, write=60, pool=10)
        with httpx.Client(timeout=to) as c:
            with c.stream("POST", completions_url(endpoint, mode), json=payload,
                          headers=_headers(api_key)) as r:
                if r.status_code != 200:
                    body = r.read().decode(errors="replace")[:400]
                    res.error = f"HTTP {r.status_code}: {body}"
                    res.total_s = time.perf_counter() - t0
                    return res
                for line in r.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("usage"):
                        res.usage = {**(res.usage or {}), **chunk["usage"]}
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    text = choices[0].get("text")
                    if text is None:  # tolerate chat-style deltas
                        d = choices[0].get("delta") or {}
                        # thinking models stream reasoning_content while
                        # content stays null; both are real token arrivals
                        text = (d.get("content") or d.get("reasoning_content")
                                or d.get("reasoning"))
                    if text:
                        now = time.perf_counter() - t0
                        if res.ttft_s is None:
                            res.ttft_s = now
                        res.token_times.append(now)
                        res.gen_chars += len(text)
                        if len(res.gen_sample) < 200:
                            res.gen_sample += text
        res.ok = res.ttft_s is not None
        if not res.ok:
            res.error = "stream produced no tokens"
    except Exception as e:  # noqa: BLE001 — report, don't crash the suite
        res.error = f"{e.__class__.__name__}: {e}"
    res.total_s = time.perf_counter() - t0
    return res


def probe(endpoint: str, model: str | None, api_key: str | None = None) -> dict:
    """Endpoint capability probe (also used by `modelmeter doctor`)."""
    caps: dict = {"endpoint": endpoint}
    try:
        with httpx.Client(timeout=10) as c:
            r = c.get(endpoint.rstrip("/") + "/models", headers=_headers(api_key))
            caps["reachable"] = r.status_code == 200
            if r.status_code == 200:
                ids = [m.get("id") for m in r.json().get("data", [])]
                caps["models"] = ids
                if not model and ids:
                    caps["probed_model"] = ids[0]
                    model = ids[0]
            else:
                caps["models_error"] = f"HTTP {r.status_code}"
    except Exception as e:  # noqa: BLE001
        caps["reachable"] = False
        caps["models_error"] = str(e)
        return caps
    if not model:
        caps["streaming"] = False
        caps["error"] = "no model available to probe"
        return caps
    caps["probed_model"] = model
    api = "completions"
    t = stream_completion(endpoint, model, "Say OK.", 4, api_key, timeout_s=60)
    if not t.ok and t.error and "404" in t.error:
        # newer llama.cpp builds expose chat only
        api = "chat"
        t = stream_completion(endpoint, model, "Say OK.", 4, api_key,
                              timeout_s=60, mode="chat")
    caps["api"] = api if t.ok else None
    caps["streaming"] = t.ok
    caps["usage_stats"] = bool(t.usage and t.usage.get("prompt_tokens"))
    caps["usage"] = t.usage
    caps["sample_ttft_ms"] = round(t.ttft_s * 1000, 1) if t.ttft_s else None
    caps["version"] = None
    try:
        with httpx.Client(timeout=5) as c:
            r = c.get(endpoint.rstrip("/") + "/../version", headers=_headers(api_key))
            if r.status_code == 200:
                caps["version"] = r.json()
    except Exception:
        pass
    if t.error:
        caps["probe_error"] = t.error
    return caps
