"""Shared CPU/RAM budgets; no host toolchain installation code."""
import os

def _available_memory_gb() -> float | None:
    try:
        import psutil
        return psutil.virtual_memory().available / (1024 ** 3)
    except Exception:
        return None


def _system_reserved_cpu_count(total_cpus: int) -> int:
    """Reserve more UI/system headroom on midrange and faster processors."""
    total_cpus = max(1, int(total_cpus or 1))
    if total_cpus >= 4:
        return 2
    if total_cpus > 1:
        return 1
    return 0


def _resource_safe_worker_count(mode: str = "HIGH", total_cpus: int | None = None,
                                available_gb: float | None = None,
                                physical_cpus: int | None = None,
                                storage_paths=None, storage_wait: bool = False, storage_only: bool = False) -> int:
    """Return a build/background concurrency level that will not swamp small PCs.

    Compiler processes are memory-heavy, so CPU count alone is not a safe
    multiplier. Reserve two logical CPUs on systems with 4+ logical CPUs
    for the editor, terminal, serial monitor and OS, then cap workers by
    currently available RAM. Compilers run below normal priority, so the
    window stays responsive while they use the rest of the processor; the
    earlier cap of physical cores minus two kept a 6-core, 12-thread PC at
    four compilers and about a quarter of its CPU.
    """
    from src.modules.runtime_resources import logical_cpu_count, physical_cpu_count
    cpus = max(1, int(total_cpus or logical_cpu_count() or 1))
    memory_gb = _available_memory_gb() if available_gb is None else available_gb
    cpu_budget = max(1, cpus - _system_reserved_cpu_count(cpus))
    if physical_cpus is None and (total_cpus is None or total_cpus == logical_cpu_count()):
        physical_cpus = physical_cpu_count()
    if physical_cpus and physical_cpus <= 2:
        # A dual-core PC without SMT headroom keeps one core for the desktop.
        cpu_budget = min(cpu_budget, max(1, physical_cpus * 2 - 2))
    if memory_gb is not None:
        if memory_gb < 0.5:
            memory_budget = 1
        elif memory_gb < 1.0:
            memory_budget = 1
        elif memory_gb < 2.0:
            memory_budget = max(1, min(2, int((memory_gb - 0.25) / 0.45)))
        else:
            # An ESP32 C++ compile often takes 0.5-1 GB and its link more, so each job is
            # budgeted 0.7 GB of the memory that is free now. The earlier 0.28 GB let a
            # 16 GB PC start two dozen compilers, and running out of memory mid-build
            # stalls the whole PC and leaves its drivers short of memory.
            memory_budget = max(1, int((memory_gb - 0.6) / 0.7))
        cpu_budget = min(cpu_budget, memory_budget)

    # CPU/RAM are not the only bottleneck: bound random I/O on HDD, removable
    # and network paths. This cache queues discovery without a synchronous
    # filesystem/device query during imports or settings-dialog construction.
    try:
        from main.core.storage_resources import storage_worker_limit
        storage_budget = storage_worker_limit(storage_paths, wait=storage_wait, only=storage_only)
        if storage_budget is not None:
            cpu_budget = min(cpu_budget, storage_budget)
    except Exception:
        pass

    normalized = str(mode or "HIGH").upper()
    if normalized == "LOW":
        return max(1, min(max(1, cpus // 2), cpu_budget))
    if normalized == "MEDIUM":
        return max(1, min(cpu_budget, max(2, (cpus + 1) // 2)))
    if normalized in ("ULTRA", "MAX", "MAXIMUM"):
        return max(1, min(cpu_budget, cpus, 32))
    if memory_gb is not None and memory_gb >= 4.0:
        return max(1, min(cpu_budget, cpus, 24))
    return max(1, min(cpu_budget, cpus, 12))


def get_optimal_compiler_jobs(mode: str | None = None, storage_paths=None,
                              storage_wait: bool = False, storage_only: bool = False) -> int:
    """Dynamically determine the best compiler concurrency using real-time available RAM and user settings."""
    if not mode:
        try:
            from main.core.config import _load_raw_config
            mode = _load_raw_config().get("shared", {}).get("cpu_multithreading", "HIGH")
        except Exception:
            mode = "HIGH"
    current_avail_gb = _available_memory_gb()
    norm_mode = str(mode or "HIGH").upper()
    if norm_mode in ("LOW", "MEDIUM"):
        effective_mode = norm_mode
    else:
        effective_mode = "MAX" if (current_avail_gb is not None and current_avail_gb >= 4.0) else "HIGH"
    return _resource_safe_worker_count(effective_mode, available_gb=current_avail_gb,
                                       storage_paths=storage_paths, storage_wait=storage_wait,
                                       storage_only=storage_only)


_max_cpu_jobs = str(_resource_safe_worker_count("HIGH"))

os.environ["PLATFORMIO_BUILD_JOBS"] = _max_cpu_jobs
os.environ["PLATFORMIO_RUN_JOBS"] = _max_cpu_jobs
os.environ["PLATFORMIO_SETTING_ENABLE_CACHE"] = "true"
os.environ["SCONSFLAGS"] = f"-j{_max_cpu_jobs}"


__all__ = ["_available_memory_gb", "_system_reserved_cpu_count", "_resource_safe_worker_count", "get_optimal_compiler_jobs", "_max_cpu_jobs"]
