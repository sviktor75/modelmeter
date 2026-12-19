"""ModelMeter CLI: version | detect | doctor | run."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__


def _fmt_mib(x):
    return f"{x / 1048576:.0f}MiB" if isinstance(x, (int, float)) else "-"


def cmd_detect(args) -> int:
    from .detect import detect_hardware

    hw = detect_hardware()
    cpu = hw["cpu"]
    print(f"CPU:  {cpu.get('model')}  "
          f"({cpu.get('cores_physical')} cores / {cpu.get('threads')} threads)")
    ram = cpu.get("ram_bytes")
    print(f"RAM:  {ram / 2**30:.0f} GiB" if ram else "RAM:  ?")
    osi = hw["os"]
    print(f"OS:   {osi.get('os')}  kernel {osi.get('kernel')} {osi.get('arch')}")
    if not hw["gpus"]:
        print("GPUs: none detected"
              + (f" ({hw.get('detection_warning')})"
                 if hw.get("detection_warning") else ""))
    for g in hw["gpus"]:
        cap_w, cap_g = g.get("pcie_width_cap"), g.get("pcie_gen_cap")
        cap = f"Gen{cap_g} x{cap_w}" if cap_w else "cap: n/a (run with sudo?)"
        note = ""
        if cap_w and g.get("pcie_width_neg") and g["pcie_width_neg"] < cap_w:
            note = "  <-- DOWNGRADED"
        print(f"GPU{g['index']}: {g['model']}  {_fmt_mib(g['vram_total_bytes'])}  "
              f"{g['pci_bdf']}  negotiated Gen{g.get('pcie_gen_neg')} "
              f"x{g.get('pcie_width_neg')}  capable {cap}{note}")
    if args.json:
        Path(args.json).write_text(json.dumps(hw, indent=2))
        print(f"\nwrote {args.json}")
    return 0


def cmd_doctor(args) -> int:
    from .openai_client import probe

    caps = probe(args.endpoint, args.model, args.api_key)
    print(json.dumps(caps, indent=2))
    return 0 if caps.get("streaming") else 1


def cmd_run(args) -> int:
    from .config import load_config
    from .engine import run_suite

    try:
        cfg = load_config(args.config)
    except FileNotFoundError:
        raise SystemExit(
            f"config file not found: {args.config}\n"
            f"create one with:  modelmeter init-config --endpoint "
            f"http://127.0.0.1:8080/v1 -o {args.config}")
    record = run_suite(cfg)

    out_dir = Path(args.out or "results")
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = (record["model"].get("name") or "model").lower()
    slug = "".join(c if c.isalnum() else "-" for c in slug).strip("-")
    path = out_dir / f"{slug}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(record, indent=2))

    print(f"\n{'case':<15} {'prefill tok/s':>16} {'ttft ms':>9} "
          f"{'decode tok/s':>13} {'vram peak':>10}")
    for name, c in record["cases"].items():
        st = c["stats"]
        pf = st.get("prefill_tps", {}).get("median")
        sd = st.get("prefill_tps", {}).get("stdev")
        dec = st.get("decode_tps", {}).get("median")
        ttft = st.get("ttft_s", {}).get("median")
        vp = max((g.get("vram_used_peak") or 0
                  for g in (c["resources"].get("gpus") or {}).values()),
                 default=None)
        print(f"{name:<15} "
              f"{f'{pf:.0f} ± {sd:.1f}' if pf else '-':>16} "
              f"{f'{ttft * 1000:.0f}' if ttft else '-':>9} "
              f"{f'{dec:.1f}' if dec else '-':>13} "
              f"{_fmt_mib(vp):>10}  [{c['status']}]")
    print(f"\nstatus: {record['status']}   gpus active: {record['active_gpus']}")
    print(f"result: {path}")
    print(f"hash:   {record['payload_hash'][:16]}…")
    return 0 if record["status"] == "complete" else 1


def cmd_init_config(args) -> int:
    import pathlib

    import httpx
    import yaml

    from .openai_client import probe

    caps = probe(args.endpoint, None, args.api_key)
    if not caps.get("reachable"):
        print(f"warning: endpoint not reachable: {caps.get('models_error')}")
    model_id = caps.get("probed_model") or "default"
    quant = ctx = backend = None
    try:
        base = args.endpoint.split("/v1")[0]
        p = httpx.get(base + "/props", timeout=5)
        if p.status_code == 200:
            d = p.json()
            backend = "llama.cpp"
            quant = (d.get("model_ftype") or "").replace(" ", "_") or None
            ctx = (d.get("default_generation_settings") or {}).get(
                "params", {}).get("n_ctx") or d.get("n_ctx")
    except Exception:
        pass
    cfg = {
        "endpoint": args.endpoint,
        "backend": backend or "unknown",
        "model": {
            "id": model_id,
            "name": model_id,
            "quantization": quant,
            "context_length": ctx,
        },
        "notes": "",
        "suite": {"reps": 5, "warmup": 1, "timeout_s": 900},
    }
    out = pathlib.Path(args.out)
    out.write_text(
        "# ModelMeter run config (generated; complete the unknowns)\n"
        + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))
    print(f"wrote {out}")
    print("edit model.name / quantization / notes as needed, then:")
    print(f"  modelmeter run --config {out}")
    return 0


def cmd_push(args) -> int:
    import json as _json
    import pathlib

    import httpx

    url, key = args.url, args.key
    cfgp = pathlib.Path.home() / ".config" / "modelmeter" / "config.toml"
    if cfgp.exists():
        try:
            import tomllib
            api = tomllib.loads(cfgp.read_text()).get("api", {})
            url = url or api.get("url")
            key = key or api.get("key")
        except ImportError:
            raise SystemExit("push config needs Python >= 3.11 (tomllib)")
    if not url:
        raise SystemExit("no api url: pass --url or set [api] url in "
                         "~/.config/modelmeter/config.toml")
    raw = pathlib.Path(args.result).read_bytes()
    r = httpx.post(url.rstrip("/") + "/api/v1/runs", content=raw,
                   headers={"Authorization": f"Bearer {key or ''}"},
                   timeout=60)
    if r.status_code == 201:
        d = r.json()
        print(f"published: run #{d['id']}  model={d['model']}  "
              f"machine={d['machine']}")
        return 0
    if r.status_code == 409:
        print("already published (duplicate payload_hash)")
        return 0
    print(f"push failed: HTTP {r.status_code}: {r.text[:500]}")
    return 1


def cmd_comment(args) -> int:
    import pathlib
    import sys

    import httpx

    url, key = args.url, args.key
    cfgp = pathlib.Path.home() / ".config" / "modelmeter" / "config.toml"
    if cfgp.exists():
        import tomllib
        api = tomllib.loads(cfgp.read_text()).get("api", {})
        url = url or api.get("url")
        key = key or api.get("key")
    if not url:
        raise SystemExit("no api url: pass --url or set [api] url in "
                         "~/.config/modelmeter/config.toml")
    if args.file:
        text = pathlib.Path(args.file).read_text()
    elif args.text:
        text = args.text
    else:
        text = sys.stdin.read()
    if not text.strip():
        raise SystemExit("empty comment, nothing to send")
    r = httpx.post(url.rstrip("/") + f"/api/v1/runs/{args.run}/comments",
                   json={"text": text},
                   headers={"Authorization": f"Bearer {key or ''}"},
                   timeout=30)
    if r.status_code == 201:
        d = r.json()
        print(f"comment #{d['id']} added to run #{args.run} as {d['author']}")
        return 0
    print(f"failed: HTTP {r.status_code}: {r.text[:300]}")
    return 1


def cmd_serve(args) -> int:
    import uvicorn

    from .webserver import create_app

    print(f"ModelMeter tester UI: http://{args.host}:{args.port}")
    print("open it in a browser (from another machine: use this host's "
          "address). Ctrl-C stops.")
    uvicorn.run(create_app(), host=args.host, port=args.port,
                log_level="warning")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="modelmeter",
                                description="Local LLM inference benchmark")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("detect", help="print detected hardware profile")
    d.add_argument("--json", metavar="PATH", help="also write JSON profile")
    d.set_defaults(fn=cmd_detect)

    o = sub.add_parser("doctor", help="probe an OpenAI-compatible endpoint")
    o.add_argument("--endpoint", required=True)
    o.add_argument("--api-key")
    o.add_argument("--model")
    o.set_defaults(fn=cmd_doctor)

    r = sub.add_parser("run", help="run benchmark suite from a YAML config")
    r.add_argument("--config", required=True)
    r.add_argument("--out", help="output directory (default: results/)")
    r.set_defaults(fn=cmd_run)

    ic = sub.add_parser("init-config",
                        help="probe an endpoint and write a starter run config")
    ic.add_argument("--endpoint", required=True)
    ic.add_argument("--api-key")
    ic.add_argument("-o", "--out", default="model.yaml")
    ic.set_defaults(fn=cmd_init_config)

    pu = sub.add_parser("push", help="publish a saved result JSON to the site")
    pu.add_argument("result", help="path to result json from 'modelmeter run'")
    pu.add_argument("--url", help="site API base url (default from config.toml)")
    pu.add_argument("--key", help="ingest api key (default from config.toml)")
    pu.set_defaults(fn=cmd_push)

    cm = sub.add_parser("comment", help="attach an operator comment to a "
                                        "published run")
    cm.add_argument("run", type=int, help="published run id")
    cm.add_argument("--text", help="comment text (else --file or stdin)")
    cm.add_argument("--file", help="read comment text from file")
    cm.add_argument("--url", help="site API base url (default from config.toml)")
    cm.add_argument("--key", help="ingest api key (default from config.toml)")
    cm.set_defaults(fn=cmd_comment)

    sv = sub.add_parser("serve",
                        help="guided web tester UI (runs benchmarks locally)")
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--port", type=int, default=8756)
    sv.set_defaults(fn=cmd_serve)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
