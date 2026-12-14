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


def summarize(results_dir: Path) -> list[dict]:
    """
    Compute one summary row per number of workers, and save them in summary.csv.

    If a number of workers was measured several times (rounds), the row is the average.
    """
    # runs[4][2] = the jobs of the second round with 4 workers
    runs = defaultdict(lambda: defaultdict(list))
    with (results_dir / "jobs.csv").open(newline="", encoding="utf-8") as file:
        for job in csv.DictReader(file):
            # Our first measurements have only one round and no "round" column
            runs[int(job["workers"])][int(job.get("round", 1))].append(job)

    if 1 not in runs:
        sys.exit(f"{results_dir}: the speedup needs a run with 1 worker.")
    one_worker_makespan = mean(compute_makespan(jobs) for jobs in runs[1].values())

    summary = []
    for workers, rounds in sorted(runs.items()):
        makespans = [compute_makespan(jobs) for jobs in rounds.values()]
        speedup = one_worker_makespan / mean(makespans)
        seconds_per_job = [job_seconds(job) for jobs in rounds.values() for job in jobs]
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
        })

    with (results_dir / "summary.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    return summary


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


def draw_graph(summaries: dict[str, list[dict]], output_path: Path) -> None:
    """Draw the total time (left) and the speedup (right), one line per label."""
    worker_counts = sorted({row["workers"] for summary in summaries.values() for row in summary})
    figure, (time_axes, speedup_axes) = plt.subplots(1, 2, figsize=(11, 4.8), dpi=150)

    speedup_axes.plot(worker_counts, worker_counts, color=MUTED_COLOR, linewidth=1.5,
                      dashes=(4, 3), label="Ideal (N workers = N times faster)")

    for (label, summary), color in zip(summaries.items(), SERIES_COLORS):
        workers = [row["workers"] for row in summary]
        style = {"color": color, "linewidth": 2, "marker": "o", "markersize": 8,
                 "markeredgecolor": "white", "markeredgewidth": 1.5, "label": label}
        last = summary[-1]

        time_axes.plot(workers, [row["makespan_seconds"] / 60 for row in summary], **style)
        speedup_axes.plot(workers, [row["speedup"] for row in summary], **style)

        # Write the value only at the end of each line, so the graph stays readable
        for axes, value, text in (
            (time_axes, last["makespan_seconds"] / 60, f"{last['makespan_seconds'] / 60:.1f} min"),
            (speedup_axes, last["speedup"], f"{last['speedup']:.1f}×"),
        ):
            axes.annotate(text, (last["workers"], value), xytext=(8, 0), textcoords="offset points",
                          va="center", fontsize=9, color=TEXT_COLOR)

    style_axes(time_axes, "Total time for the batch", "Minutes", worker_counts)
    style_axes(speedup_axes, "Speedup compared to 1 worker", "Times faster", worker_counts)

    handles, labels = speedup_axes.get_legend_handles_labels()
    figure.legend(handles[1:] + handles[:1], labels[1:] + labels[:1], loc="lower center",
                  ncols=len(labels), frameon=False, labelcolor=TEXT_COLOR)
    figure.tight_layout(rect=(0, 0.07, 1, 1), w_pad=3)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output_path, facecolor="white")
    plt.close(figure)
    print(f"\nGraph saved: {output_path}")


def analyze(results_dirs: list[Path], output_path: Path, max_workers: int | None = None) -> None:
    """Summarize every result folder, then draw them together in one graph."""
    if len(results_dirs) > len(SERIES_COLORS):
        sys.exit(f"At most {len(SERIES_COLORS)} result folders fit in one graph.")
    summaries = {}
    for results_dir in results_dirs:
        environment = json.loads((results_dir / "environment.json").read_text(encoding="utf-8"))
        summary = summarize(results_dir)
        print_summary(environment["label"], summary)
        # summary.csv keeps every row. The limit is only for the graph.
        summaries[environment["label"]] = [row for row in summary
                                           if max_workers is None or row["workers"] <= max_workers]
    draw_graph(summaries, output_path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize benchmark results and draw the graph.")
    parser.add_argument("results", type=Path, nargs="+", help="one or more result folders")
    parser.add_argument("--output", type=Path, help="where to save the graph")
    parser.add_argument("--max-workers", type=int, help="leave larger worker counts out of the graph")
    args = parser.parse_args()
    analyze(args.results, args.output or args.results[0] / "graph.png", args.max_workers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
