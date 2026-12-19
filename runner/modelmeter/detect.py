"""Hardware & software detection: CPU, RAM, NVIDIA GPUs, PCIe widths, OS."""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
from pathlib import Path

from . import __version__

GTS_TO_GEN = {2.5: 1, 5.0: 2, 8.0: 3, 16.0: 4, 32.0: 5, 64.0: 6}


def _run(cmd: list[str], timeout: int = 15) -> str | None:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.stdout if out.returncode == 0 else None
    except Exception:
        return None


def _cpu() -> dict:
    model = platform.processor() or ""
    meminfo = Path("/proc/cpuinfo").read_text() if Path("/proc/cpuinfo").exists() else ""
    m = re.search(r"^model name\s*:\s*(.+)$", meminfo, re.M)
    if m:
        model = m.group(1).strip()
    phys = None
    m = re.search(r"^cpu cores\s*:\s*(\d+)", meminfo, re.M)
    if m:
        phys = int(m.group(1))
    d: dict = {"model": model, "threads": platform.os.cpu_count()}
    try:
        import psutil

        d["threads"] = psutil.cpu_count(logical=True) or d["threads"]
        d["cores_physical"] = psutil.cpu_count(logical=False) or phys
    except Exception:
        d["cores_physical"] = phys
    try:
        meminfo_mem = Path("/proc/meminfo").read_text()
        m = re.search(r"^MemTotal:\s*(\d+) kB", meminfo_mem, re.M)
        if m:
            d["ram_bytes"] = int(m.group(1)) * 1024
    except Exception:
        pass
    return d


def _normalize_bdf(bus_id: str) -> str:
    # NVML/nvidia-smi: "00000000:09:00.0" -> lspci-style "09:00.0"
    s = bus_id.lower().strip()
    parts = s.split(":")
    if len(parts) == 3:
        _dom, bus, devfn = parts
    elif len(parts) == 2:
        bus, devfn = parts
    else:
        return s
    try:
        return f"{int(bus, 16):02x}:{devfn}"
    except ValueError:
        return s


def _pcie_negotiated_via_nvidia_smi() -> list[dict]:
    out = _run([
        "nvidia-smi",
        "--query-gpu=pci.bus_id,pcie.link.gen.current,pcie.link.width.current",
        "--format=csv,noheader,nounits",
    ])
    rows = []
    for line in (out or "").splitlines():
        bits = [b.strip() for b in line.split(",")]
        if len(bits) >= 3:
            rows.append({
                "bdf": _normalize_bdf(bits[0].lower()),
                "gen": int(bits[1]) if bits[1].isdigit() else None,
                "width": int(bits[2]) if bits[2].isdigit() else None,
            })
    return rows


def _pcie_capable(bdf: str) -> dict | None:
    """Parse LnkCap from lspci. Needs root on most systems; None if unreadable."""
    for cmd in (["lspci", "-vv", "-s", bdf], ["sudo", "-n", "lspci", "-vv", "-s", bdf]):
        out = _run(cmd)
        if out and "LnkCap:" in out:
            m = re.search(
                r"LnkCap:.*?Speed\s+([\d.]+)GT/s.*?Width\s+x(\d+)", out, re.S
            )
            if m:
                return {
                    "gen": GTS_TO_GEN.get(float(m.group(1))),
                    "width": int(m.group(2)),
                }
    return None


def _gpus() -> tuple[list[dict], str | None]:
    """Return (gpus, warning). Uses NVML for enumeration, nvidia-smi for current
    PCIe link (unprivileged), lspci for link capability when permitted."""
    try:
        import pynvml as nv
    except Exception:
        return [], "pynvml (nvidia-ml-py) not available — CPU-only mode"
    try:
        nv.nvmlInit()
    except Exception as e:
        return [], f"NVML init failed ({e.__class__.__name__}) — CPU-only mode"

    negotiated = {r["bdf"]: r for r in _pcie_negotiated_via_nvidia_smi()}
    try:
        driver = nv.nvmlSystemGetDriverVersion()
    except Exception:
        driver = None

    gpus = []
    try:
        count = nv.nvmlDeviceGetCount()
    except Exception as e:
        return [], f"NVML device count failed: {e}"

    for i in range(count):
        try:
            h = nv.nvmlDeviceGetHandleByIndex(i)
            name = nv.nvmlDeviceGetName(h)
            if isinstance(name, bytes):
                name = name.decode()
            mem = nv.nvmlDeviceGetMemoryInfo(h)
            try:
                pci = nv.nvmlDeviceGetPciInfo(h)
                bdf = _normalize_bdf(pci.busId.lower() if isinstance(pci.busId, str)
                                     else pci.busId.decode().lower())
            except Exception:
                bdf = None
            neg = negotiated.get(bdf, {}) if bdf else {}
            entry = {
                "index": i,
                "model": name,
                "vram_total_bytes": mem.total,
                "pci_bdf": bdf,
                "pcie_gen_neg": neg.get("gen"),
                "pcie_width_neg": neg.get("width"),
            }
            if bdf:
                cap = _pcie_capable(bdf)
                if cap:
                    entry["pcie_gen_cap"] = cap["gen"]
                    entry["pcie_width_cap"] = cap["width"]
            gpus.append(entry)
        except Exception:
            continue
    try:
        nv.nvmlShutdown()
    except Exception:
        pass
    return gpus, (None if gpus else "NVML found no GPUs — CPU-only mode")


def _os() -> dict:
    d = {
        "kernel": platform.release(),
        "arch": platform.machine(),
    }
    try:
        txt = Path("/etc/os-release").read_text()
        m = re.search(r'^PRETTY_NAME="?([^"\n]+)', txt, re.M)
        if m:
            d["os"] = m.group(1)
    except Exception:
        d["os"] = platform.system()
    return d


def detect_hardware() -> dict:
    gpus, warn = _gpus()
    hw = {
        "cpu": _cpu(),
        "gpus": gpus,
        "os": _os(),
    }
    if warn:
        hw["detection_warning"] = warn
    return hw


def detect_software(backend: str = "unknown", backend_version: str | None = None) -> dict:
    return {
        "runner": "modelmeter",
        "runner_version": __version__,
        "python": platform.python_version(),
        "backend": backend,
        "backend_version": backend_version,
    }
