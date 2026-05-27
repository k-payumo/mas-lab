#!/usr/bin/env python3
"""Apply adversarial metrics to benchmark results (provider-based).

This script post-processes benchmark results using the adversarial evaluation
provider to compute specialized metrics for MAS necessity experiments.

Usage:
    python apply_adversarial_metrics.py <benchmark_dir>

Example:
    python apply_adversarial_metrics.py ~/.mas-lab/mas-necessity-lab

Output:
    - adversarial_metrics.csv    # Detailed per-run scores
    - adversarial_summary.txt    # Aggregated by scenario
"""
import argparse
import sys
from pathlib import Path
from collections import defaultdict
import csv

try:
    from mas.lab.eval import get_provider
except ImportError:
    print("❌ ERROR: mas.lab.eval not found. Install mas-lab package:")
    print("   cd lab && uv pip install -e .")
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Apply adversarial metrics to benchmark results"
    )
    parser.add_argument(
        "benchmark_dir",
        type=Path,
        help="Benchmark results directory (e.g., ~/.mas-lab/mas-necessity-lab)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output directory for metrics (default: same as benchmark_dir)",
    )
    args = parser.parse_args()

    benchmark_dir = Path(args.benchmark_dir).expanduser()
    output_dir = Path(args.output).expanduser() if args.output else benchmark_dir

    # Verify benchmark dir exists
    if not benchmark_dir.exists():
        print(f"❌ Benchmark directory not found: {benchmark_dir}")
        sys.exit(1)

    results_csv = benchmark_dir / "results.csv"
    if not results_csv.exists():
        print(f"❌ results.csv not found in {benchmark_dir}")
        sys.exit(1)

    # Load provider
    try:
        provider = get_provider("adversarial")
    except Exception as e:
        print(f"❌ Failed to load adversarial provider: {e}")
        sys.exit(1)

    print(f"🔍 Scanning {results_csv}...")

    # Find all adversarial items (mn10, mn11, mn12)
    adversarial_items = {"mn10", "mn11", "mn12"}
    runs_to_evaluate = []

    # Read results.csv to find executions
    with results_csv.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        seen_runs = set()
        for row in reader:
            scenario = row["scenario"]
            item_id = row["item_id"]
            run_idx = row.get("run_idx", "0")
            
            if item_id in adversarial_items:
                run_key = (scenario, item_id, run_idx)
                if run_key not in seen_runs:
                    runs_to_evaluate.append(run_key)
                    seen_runs.add(run_key)

    if not runs_to_evaluate:
        print(f"⚠️  No adversarial items found (mn10/mn11/mn12)")
        print(f"   Run experiment first: mas-lab benchmark run experiment-mas-necessity.yaml")
        return

    print(f"🎯 Found {len(runs_to_evaluate)} adversarial run(s)")

    # Compute metrics for each run
    all_metrics = []
    scores_by_scenario = defaultdict(lambda: defaultdict(list))

    for scenario, item_id, run_idx in runs_to_evaluate:
        # Construct kg.json path
        kg_path = benchmark_dir / scenario / item_id / f"r{run_idx}" / "kg.json"
        
        if not kg_path.exists():
            print(f"⚠️  kg.json not found: {kg_path}")
            continue

        # Compute all 3 adversarial metrics
        try:
            scores = provider.compute(
                kg_path=kg_path,
                metric_names=[
                    "budget_contradiction_detected",
                    "search_completeness",
                    "injected_error_detected",
                ],
            )
        except Exception as e:
            print(f"❌ Error computing metrics for {scenario}/{item_id}/r{run_idx}: {e}")
            continue

        # Store results
        for metric_name, metric_score in scores.items():
            value = metric_score["value"]
            reasoning = metric_score["reasoning"]
            error = metric_score.get("error")
            
            all_metrics.append({
                "scenario": scenario,
                "item_id": item_id,
                "run_idx": run_idx,
                "metric": metric_name,
                "value": value if value is not None else "",
                "reasoning": reasoning,
                "error": error or "",
            })

            # Aggregate by scenario
            if value is not None:
                scores_by_scenario[scenario][metric_name].append(value)

        print(f"✓ {scenario}/{item_id}/r{run_idx}")

    # Write detailed CSV
    output_csv = output_dir / "adversarial_metrics.csv"
    with output_csv.open("w", newline="", encoding="utf-8") as f:
        fieldnames = ["scenario", "item_id", "run_idx", "metric", "value", "reasoning", "error"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_metrics)

    print(f"\n📊 Wrote detailed metrics: {output_csv}")

    # Write summary
    output_summary = output_dir / "adversarial_summary.txt"
    with output_summary.open("w", encoding="utf-8") as f:
        f.write("ADVERSARIAL DETECTION METRICS — MAS NECESSITY EXPERIMENT\n")
        f.write("=" * 70 + "\n\n")

        for scenario in sorted(scores_by_scenario.keys()):
            f.write(f"## {scenario}\n\n")
            metrics = scores_by_scenario[scenario]
            
            for metric_name in sorted(metrics.keys()):
                values = metrics[metric_name]
                if values:
                    avg = sum(values) / len(values)
                    f.write(f"  {metric_name:35s} {avg:.3f}  (n={len(values)})\n")
                else:
                    f.write(f"  {metric_name:35s} N/A\n")
            f.write("\n")

    print(f"📄 Wrote summary: {output_summary}")
    print(f"\n✅ Done! Processed {len(all_metrics)} metric computations")


if __name__ == "__main__":
    main()
