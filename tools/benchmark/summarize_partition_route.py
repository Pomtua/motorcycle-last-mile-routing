#!/usr/bin/env python3

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, stdev

METHODS = ("nn", "i1", "hgs")
LABELS = {"nn": "NN", "i1": "I1", "hgs": "HGS"}
REFERENCE = ("nn", "nn")


def load_records(sweep_dirs: list[Path]) -> list[dict]:
    records = []
    for sweep_dir in sweep_dirs:
        for path in sorted((sweep_dir / "runs").glob("*.json")):
            records.append(json.loads(path.read_text(encoding="utf-8")))
    if not records:
        raise ValueError("no partition/route runs found")
    return records


def solved_combinations(record: dict) -> dict | None:
    rows = {(row["partition"], row["route"]): row for row in record["combinations"]}
    return rows if all(row["solved"] for row in rows.values()) else None


def mean_and_deviation(by_seed: dict[int, list[float]]) -> tuple[float, float | None]:
    seed_means = [mean(values) for values in by_seed.values()]
    return mean(seed_means), stdev(seed_means) if len(seed_means) > 1 else None


def summarize(records: list[dict]) -> list[dict]:
    by_size = defaultdict(list)
    for record in records:
        by_size[record["size"]].append(record)

    summary = []
    for size, group in sorted(by_size.items()):
        matched = [(record, rows) for record in group if (rows := solved_combinations(record)) is not None]
        if not matched:
            continue
        for partition in METHODS:
            for route in METHODS:
                gaps = defaultdict(list)
                for record, rows in matched:
                    reference = rows[REFERENCE]["distance"]
                    gaps[record["instance_seed"]].append(100.0 * (rows[partition, route]["distance"] / reference - 1.0))
                cells = [rows[partition, route] for _, rows in matched]
                gap, deviation = mean_and_deviation(gaps)
                summary.append({
                    "size": size,
                    "partition": partition,
                    "route": route,
                    "instances": len(group),
                    "matched": len(matched),
                    "seeds": len(gaps),
                    "mean_gap_vs_nn_pct": gap,
                    "seed_stdev_pct": deviation,
                    "late_stops_pct": 100.0 * sum(c["late_stops"] for c in cells) / sum(c["stops"] for c in cells),
                    "late_returns": sum(c["late_returns"] for c in cells),
                    "mean_vehicles": mean(c["vehicles"] for c in cells),
                    "mean_partition_ms": mean(c["partition_ms"] for c in cells),
                    "mean_route_ms": mean(c["route_ms"] for c in cells),
                })
    if not summary:
        raise ValueError("no instance solved all nine combinations")
    return summary


def distance_cell(row: dict) -> str:
    spread = "" if row["seed_stdev_pct"] is None else f" ± {row['seed_stdev_pct']:.2f}"
    return f"{row['mean_gap_vs_nn_pct']:+.2f}{spread}"


def print_tables(summary: list[dict]) -> None:
    for size in sorted({row["size"] for row in summary}):
        rows = {(row["partition"], row["route"]): row for row in summary if row["size"] == size}
        first = rows[REFERENCE]
        print(f"\n## n = {size} ({first['matched']}/{first['instances']} instances, {first['seeds']} seeds)")
        for title, cell in (("Distance vs NN partition + NN route (%)", distance_cell),
                            ("Late stops (%)", lambda row: f"{row['late_stops_pct']:.2f}")):
            print(f"\n{title}\n")
            print("| partition \\ route | " + " | ".join(LABELS[route] for route in METHODS) + " |")
            print("|---|" + "---|" * len(METHODS))
            for partition in METHODS:
                cells = " | ".join(cell(rows[partition, route]) for route in METHODS)
                print(f"| {LABELS[partition]} | {cells} |")


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize partition x route runs into one 3x3 table per size.")
    parser.add_argument("output", type=Path, help="CSV file to write")
    parser.add_argument("sweeps", type=Path, nargs="+", help="Output directories of run_partition_route.py")
    args = parser.parse_args()

    summary = summarize(load_records(args.sweeps))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(summary[0].keys()))
        writer.writeheader()
        writer.writerows(summary)
    print_tables(summary)
    print(f"\nWrote {args.output}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(2)
