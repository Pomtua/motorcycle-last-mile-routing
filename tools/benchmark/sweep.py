import os
import re
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

INSTANCE_PATTERN = re.compile(r"^(?P<spatial>RC|R|C)_(?P<demand>D\d)_n(?P<size>\d+)_(?P<window>[a-z]+)_s(?P<seed>\d+)_instance\.json$")
PEAK_BYTES_PER_MATRIX_CELL = 50


def instance_key(path: Path) -> tuple:
    match = INSTANCE_PATTERN.match(path.name)
    if match is None:
        raise ValueError(f"unexpected instance file name: {path.name}")
    return (
        int(match["size"]),
        match["demand"],
        match["spatial"],
        match["window"],
        int(match["seed"]),
    )


def config_name(path: Path) -> str:
    _, demand, spatial, window, _ = instance_key(path)
    return f"{spatial}_{demand}_{window}"


def memory_gb(path: Path) -> float:
    return PEAK_BYTES_PER_MATRIX_CELL * instance_key(path)[0] ** 2 / 1e9


def save_text(path: Path, text: str) -> None:
    partial = path.with_suffix(".partial")
    with partial.open("w", encoding="utf-8") as output:
        output.write(text)
        output.flush()
        os.fsync(output.fileno())
    partial.replace(path)


def run_all(pending: list[Path], run, jobs: int, max_memory_gb: float) -> int:
    queue = sorted(pending, key=instance_key, reverse=True)
    running = {}
    finished = failures = 0
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        while queue or running:
            for path in list(queue):
                if len(running) >= jobs:
                    break
                used = sum(memory_gb(other) for other in running.values())
                if running and used + memory_gb(path) > max_memory_gb:
                    continue
                queue.remove(path)
                running[pool.submit(run, path)] = path
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                path = running.pop(future)
                error = future.result()
                finished += 1
                failures += error is not None
                status = "done" if error is None else f"FAILED: {error}"
                print(f"[{finished}/{len(pending)}] {path.stem} {status}  ({(time.monotonic() - start) / 60:.1f} min)",
                      file=sys.stderr, flush=True)
    return failures
