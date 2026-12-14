"""
Estimate the best speedup we can expect from our batch if all workers were equal.

Every free worker takes the next job, as with the real queue. SQS does not keep the order
of the jobs, so we try many random orders and take the average.

Usage:
    python experiments/simulate.py experiments/results/fargate --processor 8259CL
"""

import argparse
import csv
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean

from analyze import job_seconds

ORDERS = 20_000


def load_clip_seconds(results_dir: Path, processor: str) -> list[float]:
    """Return the average job time of every clip, measured on one CPU model."""
    seconds = defaultdict(list)
    with (results_dir / "jobs.csv").open(newline="", encoding="utf-8") as file:
        for job in csv.DictReader(file):
            if processor in job["processor"]:
                seconds[job["clip"]].append(job_seconds(job))
    return [mean(values) for values in seconds.values()]


def simulate_batch(jobs: list[float], workers: int) -> float:
    """Return the total time if every job goes to the worker that is free first."""
    free_at = [0.0] * workers
    for seconds in jobs:
        next_worker = free_at.index(min(free_at))
        free_at[next_worker] += seconds
    return max(free_at)


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate the batch with equal workers.")
    parser.add_argument("results", type=Path, help="results folder")
    parser.add_argument("--processor", required=True, help="use only the jobs of this CPU model")
    parser.add_argument("--workers", type=int, nargs="+", default=[2, 4, 6, 8])
    args = parser.parse_args()

    jobs = load_clip_seconds(args.results, args.processor)
    random.seed(1)  # the same random orders every time, so the result can be repeated
    print(f"{len(jobs)} clips, {sum(jobs):.0f} s of work")
    for workers in args.workers:
        speedups = []
        for _ in range(ORDERS):
            random.shuffle(jobs)
            speedups.append(sum(jobs) / simulate_batch(jobs, workers))
        print(f"{workers} workers: {mean(speedups):.2f}x")


if __name__ == "__main__":
    main()
