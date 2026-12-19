"""Background resource sampler: per-GPU VRAM/util/power + system CPU/RAM at 10 Hz."""
from __future__ import annotations

import threading
import time


def _nvml():
    try:
        import pynvml as nv

        nv.nvmlInit()
        handles = {
            i: nv.nvmlDeviceGetHandleByIndex(i) for i in range(nv.nvmlDeviceGetCount())
        }
        return nv, handles
    except Exception:
        return None, {}


class ResourceSampler:
    def __init__(self, interval: float = 0.1):
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._samples: list[dict] = []
        self._lock = threading.Lock()

    def start(self):
        self._samples = []
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        nv, handles = _nvml()
        try:
            import psutil

            psutil.cpu_percent(interval=None)  # prime
        except Exception:
            psutil = None
        procs: dict[int, object] = {}

        while not self._stop.is_set():
            sample: dict = {"gpus": {}, "system": {}}
            for idx, h in handles.items():
                g: dict = {}
                try:
                    g["vram_used"] = nv.nvmlDeviceGetMemoryInfo(h).used
                except Exception:
                    pass
                try:
                    g["util_gpu"] = nv.nvmlDeviceGetUtilizationRates(h).gpu
                except Exception:
                    pass
                try:
                    g["power_w"] = nv.nvmlDeviceGetPowerUsage(h) / 1000.0
                except Exception:
                    pass
                try:
                    pids = [p.pid for p in nv.nvmlDeviceGetComputeRunningProcesses(h)]
                    g["compute_pids"] = pids
                except Exception:
                    pids = []
                rss = 0
                if psutil and pids:
                    for pid in pids:
                        try:
                            pr = procs.get(pid) or psutil.Process(pid)
                            procs[pid] = pr
                            rss += pr.memory_info().rss
                        except Exception:
                            continue
                    g["attributed_rss"] = rss
                sample["gpus"][idx] = g
            if psutil:
                try:
                    sample["system"]["cpu_pct"] = psutil.cpu_percent(interval=None)
                    sample["system"]["ram_used"] = psutil.virtual_memory().used
                except Exception:
                    pass
            with self._lock:
                self._samples.append(sample)
            self._stop.wait(self.interval)

    def stop(self) -> dict:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        with self._lock:
            samples = list(self._samples)
        return self._aggregate(samples)

    @staticmethod
    def _aggregate(samples: list[dict]) -> dict:
        out: dict = {"samples": len(samples), "gpus": {}, "system": {}}
        if not samples:
            return out
        gpu_idx = set()
        for s in samples:
            gpu_idx |= set(s["gpus"].keys())
        for idx in sorted(gpu_idx):
            vals = [s["gpus"][idx] for s in samples if idx in s["gpus"]]

            def peak(k):
                xs = [v[k] for v in vals if k in v]
                return max(xs) if xs else None

            def avg(k):
                xs = [v[k] for v in vals if k in v]
                return sum(xs) / len(xs) if xs else None

            out["gpus"][idx] = {
                "vram_used_peak": peak("vram_used"),
                "vram_used_avg": avg("vram_used"),
                "util_gpu_peak": peak("util_gpu"),
                "util_gpu_avg": avg("util_gpu"),
                "power_w_avg": avg("power_w"),
                "power_w_peak": peak("power_w"),
                "attributed_rss_peak": peak("attributed_rss"),
                "active": bool((peak("util_gpu") or 0) > 5
                               or (peak("vram_used") or 0) > 300 * 1024 * 1024),
            }
        for k in ("cpu_pct", "ram_used"):
            xs = [s["system"][k] for s in samples if k in s["system"]]
            if xs:
                out["system"][k + "_peak"] = max(xs)
                out["system"][k + "_avg"] = sum(xs) / len(xs)
        return out
