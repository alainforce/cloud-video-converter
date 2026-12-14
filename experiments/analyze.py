"""
Turn the raw measurements (jobs.csv) into a summary table and a graph.

The important numbers:
  makespan   = first job start -> last job finish (how long the whole batch took)
  speedup    = makespan with 1 worker / makespan with N workers
  efficiency = speedup / N (100% means no worker was wasted)
  busy       = how much of the time the workers were really working

Usage (one or several result folders, one line per folder in the graph):
    python experiments/analyze.py experiments/results/local-1cpu
    python experiments/analyze.py experiments/results/A experiments/results/B --output graph.png
Add --max-workers 6 to compare them at the same worker counts.
Add --split-rounds to draw every round as its own line, instead of the average.
"""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")  # draw into a file, without opening a window
import matplotlib.pyplot as plt  # noqa: E402

# Chart colors (readable for color-blind people too)
SERIES_COLORS = ["#257de0", "#f47230", "#00b894"]
TEXT_COLOR = "#191919"
MUTED_COLOR = "#666666"
GRID_COLOR = "#e6e6e6"


def job_seconds(job: dict) -> float:
    """Return how long one job took, from its start to its finish."""
    start = datetime.fromisoformat(job["started_at"])
    return (datetime.fromisoformat(job["finished_at"]) - start).total_seconds()


def compute_makespan(jobs: list[dict]) -> float:
    """Return the seconds between the first start and the last finish."""
    first_start = min(datetime.fromisoformat(job["started_at"]) for job in jobs)
    last_finish = max(datetime.fromisoformat(job["finished_at"]) for job in jobs)
    return (last_finish - first_start).total_seconds()


def load_runs(results_dir: Path) -> dict[int, dict[int, list[dict]]]:
    """Read jobs.csv. runs[4][2] = the jobs of the second round with 4 workers."""
    runs = defaultdict(lambda: defaultdict(list))
    with (results_dir / "jobs.csv").open(newline="", encoding="utf-8") as file:
        for job in csv.DictReader(file):
            # Our first measurements have only one round and no "round" column
            runs[int(job["workers"])][int(job.get("round", 1))].append(job)
    return runs


def summarize(runs: dict[int, dict[int, list[dict]]]) -> list[dict]:
    """
    Compute one summary row per number of workers.

    If a number of workers was measured several times (rounds), the row is the average.
    """
    if 1 not in runs:
        sys.exit("The speedup needs a run with 1 worker.")
    one_worker_makespan = mean(compute_makespan(jobs) for jobs in runs[1].values())

    summary = []
    for workers, rounds in sorted(runs.items()):
        makespans = [compute_makespan(jobs) for jobs in rounds.values()]
        speedup = one_worker_makespan / mean(makespans)
        seconds_per_job = [job_seconds(job) for jobs in rounds.values() for job in jobs]
        # Different processors in one measurement make the workers unequal
        cpu_models = {job.get("processor", "") for jobs in rounds.values() for job in jobs}
        loads = []
        for jobs in rounds.values():
            jobs_per_worker = list(Counter(job["worker"] for job in jobs).values())
            # A worker that got no job at all counts as 0
            loads += jobs_per_worker + [0] * (workers - len(jobs_per_worker))
        summary.append({
            "workers": workers,
            "rounds": len(rounds),
            "jobs": len(seconds_per_job),
            "makespan_seconds": round(mean(makespans), 1),
            "fastest_round": round(min(makespans), 1),
            "slowest_round": round(max(makespans), 1),
            "speedup": round(speedup, 2),
            "efficiency_percent": round(100 * speedup / workers),
            "average_job_seconds": round(mean(seconds_per_job), 1),
            "busy_percent": round(100 * sum(seconds_per_job) / (workers * sum(makespans))),
            "fewest_jobs_per_worker": min(loads),
            "most_jobs_per_worker": max(loads),
            "cpu_models": len(cpu_models),
        })

    return summary


def save_summary(summary: list[dict], csv_path: Path) -> None:
    with csv_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)


def select_round(runs: dict[int, dict[int, list[dict]]], number: int) -> dict[int, dict[int, list[dict]]]:
    """Keep only one round."""
    return {workers: {number: rounds[number]} for workers, rounds in runs.items() if number in rounds}


def print_summary(label: str, summary: list[dict]) -> None:
    print(f"\n{label}")
    print(f"{'workers':>8} {'makespan':>10} {'speedup':>8} {'efficiency':>11} {'avg job':>8} {'busy':>5} {'jobs/worker':>12}")
    for row in summary:
        load = f"{row['fewest_jobs_per_worker']}-{row['most_jobs_per_worker']}"
        print(f"{row['workers']:>8} {row['makespan_seconds']:>8.1f} s {row['speedup']:>7.2f}x "
              f"{row['efficiency_percent']:>10}% {row['average_job_seconds']:>6.1f} s {row['busy_percent']:>4}% {load:>12}")


def style_axes(axes, title: str, y_label: str, worker_counts: list[int]) -> None:
    """Apply the same quiet look to both panels."""
    axes.set_title(title, loc="left", fontsize=12, color=TEXT_COLOR, pad=12)
    axes.set_xlabel("Number of workers", color=MUTED_COLOR)
    axes.set_ylabel(y_label, color=MUTED_COLOR)
    axes.set_xticks(worker_counts)
    axes.set_xlim(min(worker_counts) - 0.4, max(worker_counts) * 1.14)
    axes.set_ylim(bottom=0)
    axes.grid(axis="y", color=GRID_COLOR, linewidth=1)
    axes.set_axisbelow(True)
    axes.tick_params(colors=MUTED_COLOR, length=0)
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(GRID_COLOR)


def write_end_labels(axes, labels: list[tuple[int, float, str]]) -> None:
    """Write the value at the end of each line, and move labels apart if they would overlap."""
    axes.figure.canvas.draw()  # the positions below need the final scale of the axes
    points_per_pixel = 72 / axes.figure.dpi
    labels = sorted(labels, key=lambda label: label[1])
    shifts = []
    lowest_free = float("-inf")
    for workers, value, _ in labels:
        height = axes.transData.transform((workers, value))[1] * points_per_pixel
        shifts.append(max(0, lowest_free - height))
        lowest_free = height + shifts[-1] + 11
    # Share the movement between up and down, so every label stays close to its point
    for (workers, value, text), shift in zip(labels, shifts):
        axes.annotate(text, (workers, value), xytext=(9, shift - mean(shifts)),
                      textcoords="offset points", va="center", fontsize=9, color=TEXT_COLOR)


def draw_graph(summaries: dict[str, list[dict]], output_path: Path) -> None:
    """Draw the total time (left) and the speedup (right), one line per label."""
    worker_counts = sorted({row["workers"] for summary in summaries.values() for row in summary})
    figure, (time_axes, speedup_axes) = plt.subplots(1, 2, figsize=(11, 4.8), dpi=150)

    speedup_axes.plot(worker_counts, worker_counts, color=MUTED_COLOR, linewidth=1.5,
                      dashes=(4, 3), label="Ideal (N workers = N times faster)")

    has_hollow_points = False
    for (label, summary), color in zip(summaries.items(), SERIES_COLORS):
        workers = [row["workers"] for row in summary]
        style = {"color": color, "linewidth": 2, "marker": "o", "markersize": 8,
                 "markeredgecolor": "white", "markeredgewidth": 1.5, "label": label}
        time_axes.plot(workers, [row["makespan_seconds"] / 60 for row in summary], **style)
        speedup_axes.plot(workers, [row["speedup"] for row in summary], **style)
        # Hollow points: the workers had different processors, so they were not equal
        for row in summary:
            if row["cpu_models"] > 1:
                hollow = {"color": "white", "edgecolors": color, "linewidths": 2, "s": 55, "zorder": 3}
                time_axes.scatter(row["workers"], row["makespan_seconds"] / 60, **hollow)
                speedup_axes.scatter(row["workers"], row["speedup"], **hollow)
                has_hollow_points = True

    style_axes(time_axes, "Total time for the batch", "Minutes", worker_counts)
    style_axes(speedup_axes, "Speedup compared to 1 worker", "Times faster", worker_counts)

    # Write the value only at the end of each line, so the graph stays readable
    last_rows = [summary[-1] for summary in summaries.values()]
    write_end_labels(time_axes, [(row["workers"], row["makespan_seconds"] / 60,
                                  f"{row['makespan_seconds'] / 60:.1f} min") for row in last_rows])
    write_end_labels(speedup_axes, [(row["workers"], row["speedup"], f"{row['speedup']:.1f}×")
                                    for row in last_rows])

    handles, labels = speedup_axes.get_legend_handles_labels()
    handles, labels = handles[1:] + handles[:1], labels[1:] + labels[:1]
    if has_hollow_points:
        handles.append(plt.Line2D([], [], linestyle="", marker="o", markersize=7, markeredgewidth=2,
                                  markerfacecolor="white", markeredgecolor=MUTED_COLOR))
        labels.append("Hollow: workers had different CPU models")
    columns = 3
    rows = -(-len(labels) // columns)  # rounded up
    figure.legend(handles, labels, loc="lower center", ncols=columns, frameon=False, labelcolor=TEXT_COLOR)
    figure.tight_layout(rect=(0, 0.01 + 0.06 * rows, 1, 1), w_pad=3)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output_path, facecolor="white")
    plt.close(figure)
    print(f"\nGraph saved: {output_path}")


def analyze(results_dirs: list[Path], output_path: Path, max_workers: int | None = None,
            split_rounds: bool = False) -> None:
    """Summarize every result folder, then draw them together in one graph."""
    summaries = {}
    for results_dir in results_dirs:
        label = json.loads((results_dir / "environment.json").read_text(encoding="utf-8"))["label"]
        runs = load_runs(results_dir)
        # summary.csv always has the averages and every worker count. The options are for the graph.
        average = summarize(runs)
        save_summary(average, results_dir / "summary.csv")
        round_numbers = sorted({number for rounds in runs.values() for number in rounds})
        if split_rounds and len(round_numbers) > 1:
            for number in round_numbers:
                summaries[f"{label}, round {number}"] = summarize(select_round(runs, number))
        else:
            summaries[label] = average

    if len(summaries) > len(SERIES_COLORS):
        sys.exit(f"At most {len(SERIES_COLORS)} lines fit in one graph.")
    for label, summary in summaries.items():
        print_summary(label, summary)
        if max_workers is not None:
            summaries[label] = [row for row in summary if row["workers"] <= max_workers]
    draw_graph(summaries, output_path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize benchmark results and draw the graph.")
    parser.add_argument("results", type=Path, nargs="+", help="one or more result folders")
    parser.add_argument("--output", type=Path, help="where to save the graph")
    parser.add_argument("--max-workers", type=int, help="leave larger worker counts out of the graph")
    parser.add_argument("--split-rounds", action="store_true", help="draw every round as its own line")
    args = parser.parse_args()
    analyze(args.results, args.output or args.results[0] / "graph.png", args.max_workers, args.split_rounds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
