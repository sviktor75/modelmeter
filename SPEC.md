# ModelMeter — Specification v1.1

Hardware-aware benchmarking of locally-served LLMs: a downloadable tester, a data
API, and a compare website at **https://mm.vabist.com**.

Status: **M0–M3 implemented and live** (Dec 2026). Site is private behind a login
for now (§10). M4: the tester web UI (`modelmeter serve`) is live;
GitHub Release tarballs remain planned.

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
  capability vs negotiated width, OS/kernel/driver). The rest comes from the run
  config file (M4 adds the local web UI for the same fields).
- Publishing: v1 = owner-only via API key; every push is explicit and optional.

**Out (v1):** cloud APIs, model launching, AMD/Intel GPU metrics, community accounts,
quality/accuracy benchmarks (performance only).

## 3. Reference fleet (probed 2026-12)

| Machine | CPU | RAM | GPUs | OS | Notes |
|---|---|---|---|---|---|
| desktop `a6` | Ryzen 5 3600 (6c/12t) | 46 GiB | 2× RTX 3060 12G, Gen4 x8 | Ubuntu 24.04 / Mint 22.3 | dev box, GitHub push ready |
| `ai.local` (192.168.240.52) | Threadripper 1920X (12c/24t) | 125 GiB | 3× RTX 3090 24G — Gen3 **x16 / x8(downgraded) / x16** | Ubuntu 24.04.5 | GPU 41:00.0 negotiates x8 → proves PCIe auto-detect value |

First validated run (registry run #1): qwen-concept-27b Q4_K_M, dual 3060 split,
llama.cpp b13212: prefill 466→627→584 tok/s across 1k→32k, decode 26–27.5 tok/s
(with `--spec-type draft-mtp` active), TTFT 339 ms @ decode, VRAM peak ~12.9 GiB.

## 4. Architecture

```
┌──────────────────────────┐  POST /api/v1/runs       ┌───────────────────┐
│ Runner (Linux, local)    │  (Bearer key, login-     │ API (FastAPI)     │
│ modelmeter detect|doctor │  exempt) ──────────────▶ │  ├ session login │──▶ Postgres
│   run --config x.yaml    │                          │  ├ read API      │
│   push | comment         │                          │  └ static SPA ───┼── browser
└─────────┬────────────────┘                          └───────────────────┘
          │ OpenAI-compat streaming (cache disabled per request)
   model server (started & managed by the user)
```

- **Repo:** monorepo `github.com/sviktor75/modelmeter`:
  `runner/` (CLI), `api/` (service + `static/` frontend), `deploy/`, `SPEC.md`.
- **Runner stack:** Python 3.11+, `psutil`, `nvidia-ml-py`, `httpx`, PyYAML.
  Install (verified): `uv tool install "modelmeter @ git+https://github.com/sviktor75/modelmeter#subdirectory=runner"`.
- **API stack:** FastAPI + SQLAlchemy 2 + PostgreSQL; same process serves the
  static site (`api/static`). No containers (Option A).
- **Web stack:** hand-built hash-router SPA (no framework, no build step) +
  ECharts loaded on demand (UMD; the jsdelivr +esm conversion renders empty
  canvases, verified 2026-12).

## 5. Test protocol (suite `v1`) — implemented & live-validated

All token counts from the server (`usage.prompt_tokens`; fallback = chars/4.2
estimate flagged as `token_count_source: estimate`). Corpus: fixed, versioned,
deterministic sentence bank (English), seeded per case size.

| Case | Method | Metrics |
|---|---|---|
| **Prefill** @ 1k/4k/8k/16k/32k | `max_tokens=1`, streamed | TTFT; prefill tok/s = prompt_tokens / TTFT |
| **Decode** @ 128/256 | fixed short prompt, streamed, `ignore_eos` | steady-state decode tok/s (first 16 tokens dropped), TTFT, ITL p50/p95 |
| **Resource sampling** (all cases) | NVML + `/proc` at 10 Hz | per-GPU VRAM peak/avg, util %, power W, CPU %, system RAM peak |
| **Multi-GPU** | none forced; activity detected per GPU | `active_gpus`, per-GPU breakdown separate |

Protocol facts learned on real hardware (now baked into requests):
- **Cache defense (suite v1.1)**: requests carry `cache_enabled:false` +
  `cache_prompt:false` AND a unique per-rep cache-bust salt prefix. Newer
  llama.cpp builds ignore the cache flags entirely - the salt guarantees cold
  prefill on any server (+~6 tokens). `cached_tokens` recorded per rep when
  the server reports it.
- **Token arrivals** counted from `text`, `delta.content` or
  `delta.reasoning_content` - thinking models stream reasoning while
  `content` stays null.
- **API mode**: `/v1/completions`, with automatic fallback to
  `/v1/chat/completions` for chat-only servers (new llama.cpp builds).
- The tester auto-captures the **local server's full cmdline** (`ss` + `/proc`)
  and stores it as `endpoint.server_cmdline`: serving flags (`--spec-type`,
  `--cache-type-k`, `--ctx-size`, …) materially change results.
- 1 warmup + 5 measured reps per case; publish **median ± stddev** (+ min/max).
- Memory attribution: tester must run **on the same machine as the endpoint**;
  remote endpoints allowed with `remote_endpoint: true`, which labels the result.
  GPU-serving PIDs found via NVML; their RSS attributed; system figures recorded.
- Failures (timeout, context-too-long, mid-run restart) mark the run/case
  `partial`/`failed`; runs are immutable, partials never overwrite complete runs.
- Wall time per model on fleet hardware: ~10–15 min full suite.

## 6. Data model

```
Machine/HardwareProfile : cpu_model, cores, threads, ram_bytes, gpus[]
                          {index, model, vram_total_bytes, pci_bdf, pcie_gen_cap,
                           pcie_width_cap, pcie_gen_neg, pcie_width_neg},
                          os, kernel   (cap needs root on the test machine; stored
                          null with a site-side explanation when unreadable)
SoftwareProfile         : runner_version, suite_version, backend + backend_version,
                          endpoint_caps {streaming, usage_stats}
Model                   : name, family, params, quantization, context_length,
                          source_url, slug
Run                     : machine + software + model + test_config + timestamps
                          + status + submitter + payload_hash(SHA-256) + notes
                          + server_cmdline (auto-captured) + start_script (user file)
RunComment              : run_id, author, text (multi-line), created_at — editable
                          via CLI (key) or website (session)
TestCaseResult          : (run, case_name) → per-rep metrics + median/stdev/min/max
                          + merged per-case resource stats
```

Rules: a `Run` is immutable after push (re-running creates a new run); comments
are editable. Payload hash recomputed server-side on ingest: edited payloads
fail (422), duplicates rejected (409). Comparison is only valid within equal
`HardwareProfile` — API exposes `hardware=matched|any`, UI badges the difference.

## 7. Tester — CLI (v0.2) and local web UI (M4, live)

Current, working:
```
modelmeter detect [--json]                 # hardware profile incl. PCIe cap/negotiated
modelmeter doctor --endpoint URL           # probe: reachable, streaming, usage stats
modelmeter run --config run.yaml [--out D] # suite v1.1, progress, result JSON + hash
modelmeter init-config --endpoint URL -o m.yaml  # starter config from a live server
modelmeter push RESULT.json                # publish (url/key from config.toml)
modelmeter comment RUN_ID [--text|--file|stdin]
modelmeter serve [--host 0.0.0.0] [--port 8756]  # guided web tester (M4)
```
Config: `~/.config/modelmeter/config.toml` (`[api] url, key`); run config YAML
example in `runner/examples/`. Start script: `start_script:` path in the config
(published with the run); otherwise the auto-captured cmdline is used.

Live (M4): `modelmeter serve` - a guided web UI on port 8756 (binds 0.0.0.0 so
headless boxes are driven from any LAN browser): machine overview (PCIe
downgrades flagged), endpoint probe (completions/chat auto-detect), model
identity prefilled from `/v1/models`, start-script paste/upload, suite +
reps choice, live progress log, result table with per-case stats, JSON
download, one-click publish (saved config.toml key stays local).
CLI/YAML path remains for servers and automation.

## 8. Publishing & trust model

- Owner key in `MM_KEYS` (server) + `config.toml` (runner); pushes and comments
  attributed to the key's name (`sviktor75`). Others may run the tester fully
  locally; publishing for third parties arrives with phase-2 accounts.
- Server validation: required fields, known schema/suite, status enum, payload
  hash match, size caps. Rate limiting on login (10 fails → 5 min/IP).

## 9. API (live)

```
POST   /api/v1/runs                          ingest (Bearer key; login-exempt)
POST   /api/v1/runs/{id}/comments            comment (session or Bearer)
DELETE /api/v1/runs/{id}/comments/{cid}      delete own-ish (session or Bearer)
GET    /api/v1/models                        leaderboard rows (latest per model×machine)
GET    /api/v1/models/{slug}                 detail: runs + per-case stats + comments
GET    /api/v1/runs/{id}                     full immutable payload + comments
GET    /api/v1/runs/{id}/script              start script / formatted cmdline (.sh)
GET    /api/v1/runs?model=&machine=          run index
GET    /api/v1/compare?models=a,b&hardware=matched|any
GET    /api/v1/machines                      hardware dossiers
GET    /api/v1/me                            current session user
GET    /healthz                              ok + run count (open)
```
Everything not listed as exempt is behind the site login (§10).

## 10. Website (live)

- **Login gate (phase 1, private):** cookie session (signed, 7 d, HttpOnly,
  Lax, Secure behind HTTPS), users via `MM_USERS`, styled login page, inline
  error state, lockout. Making it public later = remove `MM_USERS` + restart.
- **Leaderboard:** sortable (aria-sort), filter by machine + backend.
- **Model page:** identity, prefill-vs-context curve per machine (ECharts),
  "How it was served" as formatted bash + **download .sh**, tester notes,
  operator comments with **add form + delete** (session), run history.
- **Compare:** 2–5 models, grouped bars + tables per machine, hardware
  matched/partial badges.
- **Machine pages:** dossier incl. PCIe capable vs negotiated (downgrade flagged).
- **Run page:** full raw JSON (auditable).
- **Submit results:** docs page with real install/run/push commands.
- State coverage: loading, empty, error everywhere; mobile-safe (0 px overflow,
  tested); keyboard focus rings.

## 11. Deployment (live)

- Chain: Cloudflare DNS (DNS-only) → Nginx Proxy Manager (TLS, Let's Encrypt)
  → VPS `10.148.60.8:8080`. VPS: Ubuntu 24.04.5, 2 vCPU, 5 GiB.
- **Option A, no containers:** systemd `modelmeter-api` (uvicorn), PostgreSQL
  from apt, nightly `pg_dump` cron (7 rolling copies), served by one process.
- Secrets `/etc/modelmeter/secrets` (db_pass, ingest_key, site_user, site_pass,
  auth_secret; root 0600), env `/etc/modelmeter-api.env` (root:modelmeter 640).
- Setup: `deploy/setup_vps.sh` (idempotent). Updates:
  `git -C /opt/modelmeter pull && systemctl restart modelmeter-api`.
- Note: VPS provider sets `umask 077` → app tree must be `chmod -R a+rX`.
- TODO: off-VPS backup destination.

## 12. Versioning

`runner_version` (semver), `suite_version` (v1…) travel in every payload and are
stored per run; results from different suite versions are never silently merged.

## 13. Milestones

- **M0** — repo + spec ✅
- **M1** — Runner core ✅ live-validated against llama.cpp on real fleet hardware
- **M2** — API + ingest auth + VPS deploy ✅ (login added on top)
- **M3** — Website ✅ (leaderboard, model+curves, compare, machines, run, docs)
- **M4** — Tester local web UI (`modelmeter serve`, runner v0.2) live;
  GitHub Release tarballs planned
- Phase 2 (later): community accounts, signed submissions, AMD/Intel metrics,
  long-context stress suite, accuracy suite (separate namespace)

## 14. Decision log

| # | Decision | Choice |
|---|---|---|
| 1 | Model universe | Local models only, via OpenAI-compat endpoint |
| 2 | Model lifecycle | User starts models; tester measures only |
| 3 | Backend identification | In run config (M4: UI dropdown), not auto-guessed |
| 4 | Packaging | Python via uv/pipx (git install verified); tarballs in M4 |
| 5 | Publishers v1 | Owner only (API key); tester itself open for anyone |
| 6 | Data visibility | **Site private behind login for now** (was: public); read-API & site behind session cookie, ingest key-authed. Flip to public = unset `MM_USERS` |
| 7 | Start scripts | Auto-captured cmdline published; user file wins when given; rendered as bash, downloadable |
| 8 | Hosting | Own VPS behind NPM + Cloudflare DNS, mm.vabist.com, Option A (no Docker) |
| 9 | Branding | "modelmeter", bench-instrument dark UI, amber accent (ENERGY 1/RHYTHM 2/MOTION 1) |
| 10 | Prefill integrity | KV cache disabled per request (measured: cache hit ≈ 18× fake speed) |
| 11 | Comments | Per-run operator comments, editable via CLI and site |

## 15. Open items

1. M4: tester local web UI + GitHub Releases (install one-liner from tarball).
2. Off-VPS backup destination for the nightly dumps.
3. Community publishing (phase 2): accounts, per-user keys, submission review.
4. Public relaunch of the site (decision pending; single env change).
