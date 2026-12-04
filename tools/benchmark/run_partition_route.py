#!/usr/bin/env python3

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path

from compare_one import parse_result, positive_int
from run_full import git_commit, instance_key, positive_float

PEAK_BYTES_PER_MATRIX_CELL = 50


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Cross every partition method with every route method (NN, I1, HGS) on the benchmark instances."
    )
    parser.add_argument("--output-dir", required=True, type=Path, help="Directory for one JSON record per instance")
    parser.add_argument("--partition-seconds", type=positive_float, default=0.1,
                        help="HGS partition time per customer (default 0.1 s)")
    parser.add_argument("--route-seconds", type=positive_float, default=0.03,
                        help="HGS route time per stop (default 0.03 s)")
    parser.add_argument("--hgs-seed", type=int, default=42, help="HGS random seed")
    parser.add_argument("--instances-dir", type=Path, help="Instance directory (default data/instances)")
    parser.add_argument("--build-dir", type=Path, help="Engine build directory (default engine/build)")
    parser.add_argument("--sizes", type=int, nargs="+", help="Only run these customer counts")
    parser.add_argument("--configs", nargs="+", help="Only run these configurations, e.g. RC_D1_loose")
    parser.add_argument("--seeds", type=int, nargs="+", help="Only run instances generated with these seeds")
    parser.add_argument("--limit", type=positive_int, help="Stop after this many instances in this invocation")
    parser.add_argument("--jobs", type=positive_int, default=1, help="Instances to run at the same time (default 1)")
    parser.add_argument("--max-memory-gb", type=positive_float, default=9.0,
                        help="Start another instance only while the estimated memory stays below this (default 9)")
    return parser.parse_args()


def config_name(path: Path) -> str:
    _, demand, spatial, window, _ = instance_key(path)
    return f"{spatial}_{demand}_{window}"


def memory_gb(path: Path) -> float:
    return PEAK_BYTES_PER_MATRIX_CELL * instance_key(path)[0] ** 2 / 1e9


def select_instances(args: argparse.Namespace, instances_dir: Path) -> list[Path]:
    instances = sorted(instances_dir.glob("*_instance.json"), key=instance_key)
    if args.sizes:
        instances = [path for path in instances if instance_key(path)[0] in set(args.sizes)]
    if args.configs:
        instances = [path for path in instances if config_name(path) in set(args.configs)]
    if args.seeds:
        instances = [path for path in instances if instance_key(path)[4] in set(args.seeds)]
    if not instances:
        raise ValueError(f"no instances selected in {instances_dir}")
    return instances


def check_manifest(manifest_path: Path, settings: dict, project_root: Path) -> None:
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("settings") != settings:
            raise ValueError(f"settings differ from the existing run in {manifest_path.parent}; use a new --output-dir")
        return
    manifest = {
        "benchmark": "partition_route",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_commit(project_root),
        "settings": settings,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def run_instance(executable: Path, instance: Path, output: Path, args: argparse.Namespace) -> str | None:
    completed = subprocess.run(
        [str(executable), str(instance), repr(args.partition_seconds), repr(args.route_seconds),
         "--seed", str(args.hgs_seed)],
        capture_output=True, check=False, text=True
    )
    result, parse_error = parse_result(completed.stdout)
    if completed.returncode != 0 or result is None:
        return completed.stderr.strip() or parse_error or f"exit code {completed.returncode}"
    partial = output.with_suffix(".partial")
    partial.write_text(json.dumps(result, ensure_ascii=False) + "\n", encoding="utf-8")
    partial.rename(output)
    return None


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


def main() -> int:
    args = parse_arguments()
    project_root = Path(__file__).resolve().parents[2]
    instances_dir = (args.instances_dir or project_root / "data" / "instances").resolve()
    build_dir = (args.build_dir or project_root / "engine" / "build").resolve()
    output_dir = args.output_dir.resolve()
    runs_dir = output_dir / "runs"
    executable = build_dir / "run_partition_route"
    if not executable.is_file():
        raise ValueError(f"solver executable does not exist: {executable}")

    instances = select_instances(args, instances_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    check_manifest(output_dir / "manifest.json", {
        "partition_seconds_per_customer": args.partition_seconds,
        "route_seconds_per_stop": args.route_seconds,
        "hgs_seed": args.hgs_seed,
        "instances_dir": str(instances_dir),
        "jobs": args.jobs,
    }, project_root)
    for stale in runs_dir.glob("*.partial"):
        stale.unlink()

    def output_path(path: Path) -> Path:
        return runs_dir / f"{path.stem}.json"

    pending = [path for path in instances if not output_path(path).exists()]
    print(f"{len(instances)} instances selected, {len(instances) - len(pending)} already done", file=sys.stderr)
    pending = pending[:args.limit]
    failures = run_all(pending, lambda path: run_instance(executable, path, output_path(path), args),
                       args.jobs, args.max_memory_gb)
    print(f"Finished {len(pending) - failures} instances into {runs_dir}, {failures} failed", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(2)
