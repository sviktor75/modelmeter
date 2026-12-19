# ModelMeter

Public, hardware-aware benchmarking of locally-served LLMs.

- **Spec:** [SPEC.md](SPEC.md)
- **Site:** https://mm.vabist.com *(planned)*
- **Tester:** downloadable Linux CLI — measures prefill/decode speed, TTFT, VRAM,
  CPU and PCIe link widths of a running OpenAI-compatible endpoint, publishes to
  the site on demand.

## Status

| Milestone | State |
|---|---|
| M0 — spec | ✅ |
| M1 — runner core (hw detect + test engine) | 🔨 in progress |
| M2 — API + deploy | upcoming |
| M3 — website | upcoming |
| M4 — tester web UI + releases | upcoming |

MIT licensed.
