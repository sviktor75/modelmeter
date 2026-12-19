# ModelMeter — Specification v1

Public, hardware-aware benchmarking of locally-served LLMs, with a downloadable
tester, a data API, and a compare website at **https://mm.vabist.com**.

Status: specification agreed (Dec 2026). No implementation yet.

---

## 1. Purpose

Publish trustworthy, reproducible performance numbers for local LLM inference,
where every result is bound to the exact hardware and software it was measured on.
A model's speed on an RTX 3060 and on a 3×RTX 3090 box are both "true" — the site's
job is to make hardware context first-class, not to pretend there is one number.

## 2. Scope

**In (v1):**
- Local models only, served via an **OpenAI-compatible HTTP endpoint**
  (llama.cpp `llama-server`, Ollama, vLLM, LM Studio, … all qualify).
- The model **must already be running** before a test. The tester never starts,
  stops, or manages models.
- Tester is a downloadable program for **Ubuntu-based Linux** (Desktop/Mint/servers),
  single- and multi-GPU (NVIDIA first; AMD/Intel CPU-only = best-effort later).
- Tester auto-detects machine details (CPUs, RAM, GPU count/type/VRAM, PCIe link
  capability vs negotiated width, OS/kernel/driver) and collects the rest through a
  **local web UI** (backend used, model identity, notes, model start script).
- Publishing: v1 = owner-only via API key; every push is explicit and optional.

**Out (v1):** cloud APIs, model launching, AMD/Intel GPU metrics, community accounts,
quality/accuracy benchmarks (performance only).

## 3. Reference fleet (probed 2026-12)

| Machine | CPU | RAM | GPUs | OS | Notes |
|---|---|---|---|---|---|
| desktop `a6` | Ryzen 5 3600 (6c/12t) | 46 GiB | 2× RTX 3060 12G, Gen4 x8 | Ubuntu 24.04 | dev box, GitHub push ready |
| `ai.local` (192.168.240.52) | Threadripper 1920X (12c/24t) | 125 GiB | 3× RTX 3090 24G — Gen3 **x16 / x8(downgraded) / x16** | Ubuntu 24.04.5 | GPU 41:00.0 negotiates x8 → proves PCIe auto-detect value |

## 4. Architecture

```
┌────────────────────────┐   POST /api/v1/runs    ┌──────────────┐
│ Runner (Linux, local)  │ ─────────────────────▶ │ Ingest API   │──▶ Postgres
│ CLI + engine + hw detect│                        │ (FastAPI)    │
│ local Web UI :8756     │                        └──────┬───────┘
└─────────┬──────────────┘                               │ GET /api/v1/*
          │ OpenAI-compat streaming                      ▼
   model server (user-started)                 Static web (leaderboard,
                                               model pages, compare)
                                               served at mm.vabist.com
```

- **Repo:** single monorepo `github.com/sviktor75/modelmeter`
  (`runner/`, `api/`, `web/`, `schemas/`, `SPEC.md`).
- **Runner stack:** Python 3.11+, `psutil`, `nvidia-ml-py`, `httpx`; install via
  `uv tool install` / `pipx`, plus GitHub Release tarball for offline boxes.
- **API stack:** FastAPI + Postgres, Docker Compose on the VPS.
- **Web stack:** static export (Astro or SvelteKit) + ECharts; no server-side rendering.

## 5. Test protocol (suite `v1`)

All token counts from the server's tokenizer via the API (`usage` / token-count
endpoints); test corpus = fixed, versioned, deterministic English text.

| Case | Method | Metrics |
|---|---|---|
| **Prefill** @ 1k/4k/8k/16k/32k tokens | prompt with `max_tokens=1`, streamed | prefill tok/s, TTFT |
| **Decode** @ 128/256 tokens | fixed short prompt, streamed | steady-state decode tok/s (first 16 tokens excluded), TTFT, ITL p50/p95 |
| **Resource sampling** (all cases) | NVML + `/proc` at 10 Hz | per-GPU VRAM peak/avg, GPU util %, GPU power W, CPU % (aggregate), system RAM peak |
| **Multi-GPU** | GPU assignment recorded (`gpus_used`, `tensor_split`) | per-GPU breakdown kept separate |

- 1 warmup + 5 measured repetitions per case; publish **median ± stddev** (+ min/max).
- Memory attribution: the tester must run **on the same machine as the endpoint**
  (per-machine testing is the design intent). GPU-serving PIDs are auto-discovered
  via NVML process lists; their RSS + VRAM is attributed to the run, system-wide
  figures recorded alongside. Remote endpoint allowed only with `--remote`, which
  nulls memory metrics and labels the result accordingly.
- Failure handling: timeouts, context-too-long, server restart mid-run → run marked
  `partial`/`failed` with per-case status; partials never overwrite a complete run.
- Estimated wall time per model on fleet hardware: ~5–15 min.

## 6. Data model

```
Machine/HardwareProfile : cpu_model, cores, threads, ram_bytes, gpus[]
                          {index, model, vram_bytes, pci_bdf, pcie_gen_cap,
                           pcie_width_cap, pcie_gen_neg, pcie_width_neg, numa?},
                          os, kernel, nvidia_driver, cuda_version
SoftwareProfile         : runner_version, suite_version, backend
                          {name: llama.cpp|ollama|vllm|other, version}, extra libs
Model                   : name, family, params, architecture, quantization,
                          context_length, source_url, slug
Run                     : machine + software + model + test config + timestamps
                          + status + submitter + payload_hash + notes
RunAttachment           : e.g. the model start script (bash), type-tagged, stored
                          as text, displayed publicly on the run page
TestCaseResult          : (run, case_name) → metric values, rep statistics
```

Rules: a `Run` is immutable after push; re-running creates a new run. Comparison is
only valid within equal `HardwareProfile` — the API exposes `hardware_match` filtering
and the UI warns on mismatched comparisons. Every payload is hashed (SHA-256) from
day one so later signing/anti-tamper is non-breaking.

## 7. Tester UX

Primary flow (interactive):
1. `modelmeter` → hardware auto-detect, opens/serves UI on `localhost:8756`
   (headless servers: `modelmeter serve --listen 0.0.0.0` and open from a laptop,
   or `modelmeter run --config run.yaml` fully scripted).
2. UI step — **hardware**: detected values shown, editable free-text notes
   (e.g. "GPU 2 in x8 slot", cooling, overclock).
3. UI step — **what are you serving with?**: backend dropdown + endpoint URL +
   optional API key. Connectivity + capability probe (streaming, usage stats).
4. UI step — **model identity**: prefilled from `/v1/models` where possible;
   user confirms/edits params, quantization, context length.
5. UI step — **how was it started?**: paste/upload the start script (bash) or
   command line → attached to the run, published with it.
6. Run with live progress + per-case results streaming into the page.
7. Review page → notes → **Publish** (needs API key in config) or **Save local**.
   `modelmeter report` regenerates an offline HTML report from local data anytime.

## 8. Publishing & trust model

- v1: single owner key in `~/.config/modelmeter/config.toml`; pushes attributed to
  `sviktor75`. Others may run the tester fully locally (self-service benchmarking);
  publishing for third parties arrives with phase-2 accounts.
- Server validates against JSON Schema (`schemas/`), rejects unknown suite versions,
  rate-limits per key.

## 9. API (v1)

```
POST /api/v1/runs                     ingest (Bearer key)
GET  /api/v1/models                   list + latest-aggregate metrics
GET  /api/v1/models/{slug}            detail incl. speed-vs-context curves
GET  /api/v1/runs?model=&machine=&from=
GET  /api/v1/compare?models=a,b[,c,d,e]&hardware=matched|any
GET  /api/v1/machines
GET  /healthz
```

## 10. Website

- **Leaderboard**: sortable table (model, quant, backend, prefill@4k, decode,
  TTFT, VRAM, machine); filter by machine and backend.
- **Model page**: identity, all runs grouped per machine, speed-vs-context curves.
- **Compare**: pick 2–5 models → grouped bars + curves + spec table; "hardware
  matched" badge, explicit warning when machines differ.
- **Machine page**: hardware dossier incl. PCIe widths (the x8-downgrade story
  tells itself).
- Public read, no login. Docs page pointing at the runner download + install line.

## 11. Deployment

- VPS `10.148.60.8` (root, ✅ access verified, hostname `modelmeter`):
  Ubuntu 24.04.5, 2 vCPU, 5 GiB RAM, Docker to be installed. Behind the existing
  **Nginx proxy**, domain **mm.vabist.com** (DNS terminates at Cloudflare).
  Sized comfortably for FastAPI + Postgres + static site.
- Deployed **(Option A — no containers)**: uvicorn + systemd unit
  `modelmeter-api` on port 8000, PostgreSQL from apt, nightly `pg_dump` cron,
  static placeholder served at `/`. Secrets in `/etc/modelmeter/secrets`,
  env in `/etc/modelmeter-api.env`. Setup: `deploy/setup_vps.sh` (idempotent);
  updates: `git -C /opt/modelmeter pull && systemctl restart modelmeter-api`.
- Backups: nightly `pg_dump` to volume + off-VPS copy (TBD destination).

## 12. Versioning

`runner_version` (semver), `suite_version` (v1, v2 …) and `api_version` travel in
every payload and are filterable; results from different suite versions are never
silently merged into one aggregate.

## 13. Milestones

- **M0** — repo + this spec *(this commit)*
- **M1** — Runner core: hw detect (incl. PCIe cap/negotiated), test engine suite v1,
  local JSON output, headless config mode
- **M2** — API + schemas + ingest auth; deploy to VPS behind proxy
- **M3** — Web: leaderboard → model page → compare
- **M4** — Tester web UI (steps in §7), start-script attachment, push flow, GitHub
  Release + install docs
- Phase 2 (later): community accounts, signed submissions, AMD/Intel metrics,
  long-context stress suite, accuracy suite (separate namespace)

## 14. Decision log

| # | Decision | Choice |
|---|---|---|
| 1 | Model universe | Local models only, via OpenAI-compat endpoint |
| 2 | Model lifecycle | User starts models; tester measures only |
| 3 | Backend identification | Asked in tester UI, not auto-guessed |
| 4 | Packaging | Python via uv/pipx + release tarball |
| 5 | Publishers v1 | Owner only (API key); tester itself open for anyone |
| 6 | Data visibility | Public, no login to read |
| 7 | Start scripts | User-supplied bash attached & published with run |
| 8 | Hosting | Own VPS behind Nginx proxy, domain mm.vabist.com |
| 9 | Branding | "modelmeter" |

## 15. Open items

1. License for the public repo (suggest MIT for runner+web; decide before
   announcing it for others to use).
2. Test corpus language/content (v1: English; fixed seed text).
3. Whether `ai.local` also hosts the site mirror (not planned).
