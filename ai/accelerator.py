"""Local NVIDIA process attribution. Unknown measurements never qualify a GPU run."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def local_dll_paths():
    if os.name != "nt":
        return []
    base = Path(getattr(sys, "_MEIPASS", Path(sys.prefix) / "Lib/site-packages"))
    dirs = [base / "nvidia/cu13/bin/x86_64", base / "nvidia/cu13/bin", base / "nvidia/cublas/bin"]
    for directory in dirs:
        if directory.is_dir() and str(directory) not in os.environ.get("PATH", "").split(
            os.pathsep
        ):
            os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
    return [os.add_dll_directory(str(d)) for d in dirs if d.is_dir()]


DLL_PATHS = local_dll_paths()


def gpu_memory(pid=None):
    pid = int(pid or os.getpid())
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None

    def run(cmd):
        return subprocess.check_output(
            cmd,
            timeout=5,
            text=True,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    try:
        rows = run(
            [exe, "--query-compute-apps=pid,used_gpu_memory", "--format=csv,noheader,nounits"]
        )
        for line in rows.splitlines():
            owner, _, value = line.partition(",")
            if owner.strip() == str(pid) and value.strip().isdigit():
                return int(value)
        if os.name == "nt":
            # WDDM can omit per-process memory from nvidia-smi.
            ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            cmd = f"(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory -Filter \"Name LIKE 'pid_{pid}[_]%'\" | Measure-Object DedicatedUsage -Sum).Sum"
            return (
                int(run([str(ps), "-NoProfile", "-NonInteractive", "-Command", cmd]).strip())
                // 1048576
            )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def supports_offload():
    try:
        import llama_cpp

        return bool(llama_cpp.llama_supports_gpu_offload())
    except (ImportError, AttributeError, OSError, RuntimeError):
        return False


def load_native(factory, path, device, context, layers):
    automatic = device == "auto"
    reason = None
    if device != "cpu":
        if supports_offload():
            levels = [-1, 12, 4] if layers == "auto" else [int(layers)]
            if layers != "auto" and not 1 <= levels[0] <= 256:
                raise ValueError("Invalid GPU layers")
            before = gpu_memory() or 0
            for count in levels:
                try:
                    model = factory(
                        model_path=str(path), n_gpu_layers=count, n_ctx=context, verbose=False
                    )
                except (RuntimeError, MemoryError, OSError, ValueError):
                    reason = "gpu_load_failed"
                    continue
                for delay in (0, 1):
                    time.sleep(delay)
                    used = gpu_memory()
                    if used and used > before:
                        return model, dict(
                            backend="llama_cpp",
                            device="gpu",
                            gpu_layers=count,
                            gpu_mib=used,
                            fallback_reason=None,
                        )
                model.close()
                reason = "gpu_unverified"
                break
        else:
            reason = "gpu_unsupported"
        if not automatic:
            raise RuntimeError(reason)
    model = factory(model_path=str(path), n_gpu_layers=0, n_ctx=context, verbose=False)
    return model, dict(
        backend="llama_cpp", device="cpu", gpu_layers=0, gpu_mib=0, fallback_reason=reason
    )
