#!/usr/bin/env python3

import argparse
import json
import sys
from pathlib import Path

from summarize_full import mean, merged_records, print_table, write_csv
from sweep import instance_key

CASE = "ortools_split_hgs_time"


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare OR-Tools with the HGS partition of the partition x route runs at the same time budget."
    )
    parser.add_argument("output_dir", type=Path, help="Directory for summary.csv")
    parser.add_argument("--ortools", type=Path, required=True, help="run_full.py directory with OR-Tools runs")
    parser.add_argument("--partition-route", type=Path, required=True, help="run_partition_route.py directory")
    return parser.parse_args()


def ortools_results(directory: Path) -> dict[str, dict]:
    results = {}
    for name, cases in merged_records([directory]).items():
        record = cases.get(CASE)
        result = record and record.get("result")
        if result and result.get("solved") is True and result.get("valid") is True:
            results[Path(name).stem] = result
    return results


def hgs_partitions(directory: Path) -> dict[str, dict]:
    partitions = {}
    for path in sorted((directory / "runs").glob("*.json")):
        combinations = json.loads(path.read_text(encoding="utf-8"))["combinations"]
        chosen = [item for item in combinations if item["partition"] == "hgs" and item["solved"]]
        if chosen:
            partitions[path.stem] = chosen[0]
    return partitions


def main() -> int:
    args = parse_arguments()
    ortools = ortools_results(args.ortools.resolve())
    hgs = hgs_partitions(args.partition_route.resolve())
    names = sorted(set(ortools) & set(hgs))
    if not names:
        raise ValueError("no instance has both an OR-Tools run and an HGS partition")
    size_of = {name: instance_key(Path(name + ".json"))[0] for name in names}
    rows = []
    for size in sorted(set(size_of.values())):
        group = [name for name in names if size_of[name] == size]
        gaps = [(hgs[name]["partition_distance"] / ortools[name]["distance_cost"] - 1.0) * 100.0 for name in group]
        overruns = [(ortools[name]["runtime_ms"] / ortools[name]["time_budget_ms"] - 1.0) * 100.0 for name in group]
        rows.append({
            "size": size,
            "instances": len(group),
            "mean_ortools_distance_km": mean([ortools[name]["distance_cost"] / 1000.0 for name in group]),
            "mean_hgs_distance_km": mean([hgs[name]["partition_distance"] / 1000.0 for name in group]),
            "mean_hgs_vs_ortools_pct": mean(gaps),
            "min_hgs_vs_ortools_pct": min(gaps),
            "max_hgs_vs_ortools_pct": max(gaps),
            "hgs_better": sum(gap < 0 for gap in gaps),
            "mean_ortools_vehicles": mean([ortools[name]["route_count"] for name in group]),
            "mean_hgs_vehicles": mean([hgs[name]["vehicles"] for name in group]),
            "mean_ortools_overrun_pct": mean(overruns),
            "max_ortools_overrun_pct": max(overruns),
        })
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.output_dir / "summary.csv", rows)
    print(f"{len(names)} instances with both runs ({len(ortools)} OR-Tools, {len(hgs)} HGS partitions)",
          file=sys.stderr)
    print_table("HGS partition vs OR-Tools", rows, [
        ("n", "size"), ("instances", "instances"), ("OR-Tools km", "mean_ortools_distance_km"),
        ("HGS km", "mean_hgs_distance_km"), ("HGS vs OR-Tools %", "mean_hgs_vs_ortools_pct"),
        ("min %", "min_hgs_vs_ortools_pct"), ("max %", "max_hgs_vs_ortools_pct"), ("HGS better", "hgs_better"),
        ("OR-Tools vehicles", "mean_ortools_vehicles"), ("HGS vehicles", "mean_hgs_vehicles"),
        ("OR-Tools overrun %", "mean_ortools_overrun_pct"), ("max overrun %", "max_ortools_overrun_pct"),
    ])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(2)
