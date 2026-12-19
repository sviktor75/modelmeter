# ModelMeter

Public, hardware-aware benchmarking of locally-served LLMs.

- **Spec:** [SPEC.md](SPEC.md)
- **Site:** https://mm.vabist.com *(planned)*
- **Tester:** downloadable Linux CLI — measures prefill/decode speed, TTFT, VRAM,
  CPU and PCIe link widths of a running OpenAI-compatible endpoint, publishes to
  the site on demand.

## Quickstart

```bash
curl -fsSL https://mm.vabist.com/install.sh | sh
```

## Status

| Milestone | State |
|---|---|
| M0 — spec | ✅ |
| M1 — runner core (hw detect + test engine) | ✅ validated live on qwen-concept-27b |
| M2 — API + deploy | ✅ live: VPS `:8080`, mm.vabist.com via NPM, private behind login |
| M3 — website | ✅ live at mm.vabist.com |
| M4 — tester web UI + releases | upcoming |

MIT licensed.
