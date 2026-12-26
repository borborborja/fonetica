"""CPU budget and model lifetime for the single-job queue."""

import math
import os
from pathlib import Path


def cpu_count():
    # os.cpu_count() can include CPUs outside a container's cpuset and quota.
    available = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else (os.cpu_count() or 1)
    try:
        quota, period = Path('/sys/fs/cgroup/cpu.max').read_text().split()
        if quota != 'max':
            available = min(available, math.ceil(int(quota) / int(period)))
    except (OSError, ValueError, ZeroDivisionError):
        pass
    return max(1, available)


def memory_limit():
    # Use both the host's available memory and the cgroup's hard limit.
    limits = []
    try:
        with Path('/proc/meminfo').open() as stream:
            for line in stream:
                if line.startswith('MemAvailable:'):
                    limits.append(int(line.split()[1]) * 1024)
                    break
    except (OSError, ValueError):
        pass
    for name in ('memory.max', 'memory/memory.limit_in_bytes'):
        try:
            limits.append(int((Path('/sys/fs/cgroup') / name).read_text()))
        except (OSError, ValueError):
            pass
    return min(limits, default=0)


class Budget:
    """Choose one process per model or release each before starting the next."""

    def __init__(self, *, available, memory, model, engine, online):
        mode = os.getenv('CPU_MODE', 'auto').strip().lower()
        if mode not in {'auto', 'parallel', 'serial'}:
            raise ValueError('CPU_MODE ha de ser auto, parallel o serial.')
        try:
            threads = int(os.getenv('CPU_THREADS', '0'))
            ttl = int(os.getenv('MODEL_KEEPALIVE_SECONDS', '900'))
        except ValueError:
            raise ValueError('CPU_THREADS i MODEL_KEEPALIVE_SECONDS han de ser nombres enters.') from None
        if not 0 <= threads <= 128 or not 0 <= ttl <= 86400:
            raise ValueError('CPU_THREADS admet 0–128 i MODEL_KEEPALIVE_SECONDS admet 0–86400.')
        budget = min(available, threads or 12)
        # Keep a generous margin for Xeus, temporary audio, and full-size PyTorch weights.
        required_gib = (
            6
            if engine == 'faster-whisper' or online
            else (8 if model in {'tiny', 'base', 'small'} else 12 if model == 'medium' else 16)
        )
        low_memory = memory < required_gib * 1024**3
        self.parallel = (
            not online
            and budget >= 2
            and (mode == 'parallel' or (mode == 'auto' and not low_memory and budget >= 4))
        )
        self.keepalive = 0 if (low_memory and mode != 'parallel') or mode == 'serial' else ttl
        support = min(4, max(1, budget // 2)) if self.parallel else min(8, budget)
        self.threads = {
            'phoneticxeus': min(8, budget - support if self.parallel else budget),
            'whisper': support,
        }


def current_budget():
    from model_catalog import whisper_engine
    from online_whisper import whisper_provider
    from settings import WHISPER_MODEL

    online = whisper_provider() == 'openai'
    return Budget(
        available=cpu_count(),
        memory=memory_limit(),
        model=WHISPER_MODEL,
        engine='online' if online else whisper_engine(),
        online=online,
    )
