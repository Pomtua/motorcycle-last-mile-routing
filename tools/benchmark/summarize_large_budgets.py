#!/usr/bin/env python3

import argparse
import sys
from pathlib import Path

from summarize_full import mean, median, merged_records, print_table, write_csv
from sweep import instance_key


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare HGS-only sweeps run at several time budgets on the same instances."
    )
    parser.add_argument("output_dir", type=Path, help="Directory for summary.csv")
    parser.add_argument("--budget", action="append", required=True, metavar="SECONDS_PER_CUSTOMER=DIR",
                        help="Sweep directory holding the hgs runs of one budget")
    return parser.parse_args()


def parse_budgets(specs: list[str]) -> dict[float, Path]:
    budgets = {}
    for spec in specs:
        value, _, directory = spec.partition("=")
        if not directory:
            raise ValueError(f"--budget must look like 0.1=results/v2/large-budget-0.1, got {spec!r}")
        budgets[float(value)] = Path(directory).resolve()
    return dict(sorted(budgets.items()))


def solved_results(directory: Path) -> dict[str, dict]:
    results = {}
    for name, cases in merged_records([directory]).items():
        record = cases.get("hgs")
        result = record and record.get("result")
        if result and result.get("solved") is True and result.get("valid") is True:
            results[name] = result
    return results


def summarize(results: dict[float, dict[str, dict]], instances: list[str]) -> list[dict]:
    size_of = {name: instance_key(Path(Path(name).stem + ".json"))[0] for name in instances}
    sizes = sorted(set(size_of.values()))
    rows = []
    for size in sizes:
        group = [name for name in instances if size_of[name] == size]
        best = {name: min(results[budget][name]["distance_cost"] for budget in results) for name in group}
        for budget, by_instance in results.items():
            chosen = [by_instance[name] for name in group]
            rows.append({
                "size": size,
                "seconds_per_customer": budget,
                "instances": len(group),
                "mean_distance_km": mean([result["distance_cost"] / 1000.0 for result in chosen]),
                "mean_gap_to_best_pct": mean([
                    (by_instance[name]["distance_cost"] / best[name] - 1.0) * 100.0 for name in group
                ]),
                "max_gap_to_best_pct": max(
                    (by_instance[name]["distance_cost"] / best[name] - 1.0) * 100.0 for name in group
                ),
                "mean_improvement_over_seed_pct": mean([
                    (1.0 - result["distance_cost"] / result["seed_distance_cost"]) * 100.0 for result in chosen
                ]),
                "no_improvement_over_seed": sum(result["hgs_stats"]["iteration_of_best"] == 0 for result in chosen),
                "median_iterations": median([result["iterations"] for result in chosen]),
                "over_budget": sum(result["within_time_budget"] is not True for result in chosen),
                "max_over_budget_ms": max(result["budget_exceeded_ms"] for result in chosen),
            })
    return rows


def main() -> int:
    args = parse_arguments()
    budgets = parse_budgets(args.budget)
    results = {budget: solved_results(directory) for budget, directory in budgets.items()}
    every = sorted(set.union(*(set(by_instance) for by_instance in results.values())))
    instances = [name for name in every if all(name in by_instance for by_instance in results.values())]
    if not instances:
        raise ValueError("no instance was solved at every budget")
    rows = summarize(results, instances)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.output_dir / "summary.csv", rows)
    print(f"{len(instances)} of {len(every)} instances solved at every budget", file=sys.stderr)
    print_table("HGS by time budget", rows, [
        ("n", "size"), ("s/customer", "seconds_per_customer"), ("instances", "instances"),
        ("mean km", "mean_distance_km"), ("gap to best %", "mean_gap_to_best_pct"),
        ("max gap %", "max_gap_to_best_pct"), ("vs seed %", "mean_improvement_over_seed_pct"),
        ("no gain", "no_improvement_over_seed"), ("iterations", "median_iterations"),
        ("over budget", "over_budget"), ("max over ms", "max_over_budget_ms"),
    ])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(2)
