"""
The main experiment: convert the same videos with different numbers of workers.

For each number of workers:
  1. start that many workers and wait until they are ready
  2. put all the jobs on the queue at once, with new job ids
  3. wait until every job is done
  4. read the times from the done.json files and save them in jobs.csv

At the end, analyze.py computes the speedup and draws the graph.

Usage (local):
    python experiments/run_benchmark.py --name local-1cpu --worker-cpus 1
Usage (AWS):
    python experiments/run_benchmark.py --name fargate --target ecs --cluster NAME --service NAME
Add a number of workers to an existing measurement:
    python experiments/run_benchmark.py --name local-1cpu --worker-cpus 1 --workers 6 --append
If that number was already measured, --append repeats it, and analyze.py uses the average.
"""

import argparse
import csv
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import boto3
from dotenv import load_dotenv

from analyze import analyze
from scalers import DockerScaler, EcsScaler

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"
# The clips are uploaded once. Every run reads the same objects.
CLIPS_PREFIX = "input/benchmark"
# The times come from the workers, so checking rarely doesn't change the results.
# Every check sends S3 requests, and on AWS those cost a little money.
CHECK_EVERY_SECONDS = 10
# AWS updates the message counters of a queue with a delay of a minute or more,
# so a queue that is already empty can still report a message.
QUEUE_EMPTY_TIMEOUT_SECONDS = 180


class Benchmark:
    """Send batches of jobs, and collect their timings."""

    def __init__(self, region: str, bucket: str, queue_name: str):
        self._s3 = boto3.client("s3", region_name=region)
        self._sqs = boto3.client("sqs", region_name=region)
        self._bucket = bucket
        self._queue_url = self._sqs.get_queue_url(QueueName=queue_name)["QueueUrl"]

    def _list_objects(self, prefix: str) -> dict[str, int]:
        """Return {key: size} for the objects that start with this prefix."""
        response = self._s3.list_objects_v2(Bucket=self._bucket, Prefix=prefix)
        return {item["Key"]: item["Size"] for item in response.get("Contents", [])}

    def _read_json(self, key: str) -> dict:
        return json.loads(self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read())

    def upload_clips(self, clips: list[Path]) -> list[str]:
        """Upload the clips that are not in S3 yet, and return all their keys."""
        existing = self._list_objects(f"{CLIPS_PREFIX}/")
        keys = []
        for clip in clips:
            key = f"{CLIPS_PREFIX}/{clip.name}"
            if existing.get(key) != clip.stat().st_size:
                self._s3.upload_file(str(clip), self._bucket, key)
            keys.append(key)
        return keys

    def count_waiting_jobs(self) -> int:
        """Return how many messages are waiting or being processed (an estimate by SQS)."""
        names = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
        response = self._sqs.get_queue_attributes(QueueUrl=self._queue_url, AttributeNames=names)
        return sum(int(response["Attributes"][name]) for name in names)

    def wait_until_queue_is_empty(self) -> None:
        """Other jobs in the queue would make the measurement wrong, so refuse to start with them."""
        deadline = time.monotonic() + QUEUE_EMPTY_TIMEOUT_SECONDS
        while waiting := self.count_waiting_jobs():
            if time.monotonic() > deadline:
                raise RuntimeError(f"The queue still has {waiting} job(s). Let them finish first.")
            print(f"  the queue reports {waiting} job(s), checking again", flush=True)
            time.sleep(CHECK_EVERY_SECONDS)

    def send_jobs(self, clip_keys: list[str], resolutions: list[int]) -> dict[str, str]:
        """Queue one new job per clip. Return {job_id: clip name}."""
        clip_names = {str(uuid.uuid4()): key for key in clip_keys}
        entries = []
        for index, (job_id, key) in enumerate(clip_names.items()):
            body = {"job_id": job_id, "s3_key": key, "resolutions": resolutions,
                    "uploaded_at": datetime.now(timezone.utc).isoformat()}
            entries.append({"Id": str(index), "MessageBody": json.dumps(body)})
        # SQS accepts at most 10 messages per request
        for start in range(0, len(entries), 10):
            response = self._sqs.send_message_batch(QueueUrl=self._queue_url,
                                                    Entries=entries[start:start + 10])
            if response.get("Failed"):
                raise RuntimeError(f"SQS refused some messages: {response['Failed']}")
        return {job_id: Path(key).name for job_id, key in clip_names.items()}

    def wait_for_jobs(self, job_ids: list[str], timeout_seconds: int) -> dict[str, dict]:
        """Wait until every job has a done.json, and return their contents."""
        deadline = time.monotonic() + timeout_seconds
        results = {}
        while len(results) < len(job_ids):
            if time.monotonic() > deadline:
                raise TimeoutError(f"Only {len(results)} of {len(job_ids)} jobs finished in time")
            time.sleep(CHECK_EVERY_SECONDS)
            for job_id in job_ids:
                if job_id in results:
                    continue
                keys = self._list_objects(f"output/{job_id}/")
                if f"output/{job_id}/done.json" in keys:
                    results[job_id] = self._read_json(f"output/{job_id}/done.json")
                    print(f"  {len(results)}/{len(job_ids)} jobs done", flush=True)
                elif f"output/{job_id}/failed.json" in keys:
                    error = self._read_json(f"output/{job_id}/failed.json")["error"]
                    raise RuntimeError(f"Job {job_id} failed, this run is not valid:\n{error}")
        return results


def build_rows(workers: int, round_number: int, clip_names: dict[str, str], results: dict[str, dict]) -> list[dict]:
    """Turn the done.json contents into rows for jobs.csv."""
    rows = []
    for job_id, clip_name in clip_names.items():
        done = results[job_id]
        row = {"workers": workers, "round": round_number, "job_id": job_id, "clip": clip_name}
        for name in ("worker", "processor", "attempt", "received_at", "started_at", "finished_at",
                     "download_seconds", "upload_seconds"):
            row[name] = done[name]
        for resolution, seconds in done["conversion_seconds"].items():
            row[f"seconds_{resolution}"] = seconds
        rows.append(row)
    return rows


def append_rows(csv_path: Path, rows: list[dict]) -> None:
    """Add rows to a CSV file, and write the header if the file is new."""
    columns = list(rows[0])
    is_new = not csv_path.exists()
    if not is_new:
        # Keep the columns of the existing file, so old and new rows always line up
        with csv_path.open(newline="", encoding="utf-8") as file:
            columns = next(csv.reader(file))
    with csv_path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        if is_new:
            writer.writeheader()
        writer.writerows(rows)


def count_rounds(csv_path: Path, workers: int) -> int:
    """Return how many times this number of workers was already measured."""
    if not csv_path.exists():
        return 0
    with csv_path.open(newline="", encoding="utf-8") as file:
        # Our first measurements have no "round" column
        return len({row.get("round", "1") for row in csv.DictReader(file) if int(row["workers"]) == workers})


def check_can_append(results_dir: Path, environment: dict, worker_counts: list[int]) -> None:
    """New runs may join old ones only if everything except the worker count is the same."""
    environment_path = results_dir / "environment.json"
    if not environment_path.exists():
        sys.exit(f"Nothing to append to: {environment_path} does not exist.")
    saved = json.loads(environment_path.read_text(encoding="utf-8"))
    different = [name for name in environment
                 if name not in ("label", "date") and saved.get(name) != environment[name]]
    if different:
        sys.exit(f"Refusing to append: these settings changed: {', '.join(different)}")

    # Without a "round" column, a repeated run would be mixed up with the first one
    jobs_path = results_dir / "jobs.csv"
    if jobs_path.exists() and "round" not in jobs_path.read_text(encoding="utf-8").splitlines()[0].split(","):
        repeated = [workers for workers in worker_counts if count_rounds(jobs_path, workers)]
        if repeated:
            sys.exit(f"Refusing to append: already measured with {repeated} workers, in the old file format.")


def check_target(target: str) -> None:
    """Refuse to mix local workers with real AWS queues, or the opposite."""
    endpoint_url = os.getenv("AWS_ENDPOINT_URL")
    if target == "local" and not endpoint_url:
        sys.exit("Refusing to run: --target local needs AWS_ENDPOINT_URL (see .env.example).")
    if target == "ecs" and endpoint_url:
        sys.exit("Refusing to run: --target ecs uses REAL AWS, but AWS_ENDPOINT_URL is still set.")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Measure how the processing time changes with the number of workers.")
    parser.add_argument("--name", required=True, help="name of the results folder")
    parser.add_argument("--label", help="name of the line in the graph (default: same as --name)")
    parser.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4, 6, 8])
    parser.add_argument("--append", action="store_true",
                        help="add these worker counts to an existing results folder")
    parser.add_argument("--resolutions", type=int, nargs="+", default=[480, 720])
    parser.add_argument("--clips-dir", type=Path, default=PROJECT_ROOT / "samples" / "clips")
    parser.add_argument("--timeout", type=int, default=7200, help="maximum seconds per run")
    parser.add_argument("--target", choices=["local", "ecs"], default="local")
    parser.add_argument("--worker-cpus", type=float, default=0, help="local only: CPUs per worker (0 = no limit)")
    parser.add_argument("--cluster", help="ecs only: cluster name")
    parser.add_argument("--service", help="ecs only: service name")
    args = parser.parse_args()
    if args.target == "ecs" and not (args.cluster and args.service):
        parser.error("--target ecs needs --cluster and --service")
    return args


def main() -> int:
    args = parse_arguments()
    load_dotenv(PROJECT_ROOT / ".env")
    check_target(args.target)

    clips = sorted(args.clips_dir.glob("*.mp4"))
    if not clips:
        sys.exit(f"No clips in {args.clips_dir}. Run scripts/make_benchmark_clips.py first.")

    # Never overwrite old measurements
    results_dir = RESULTS_DIR / args.name
    if results_dir.exists() and not args.append:
        sys.exit(f"{results_dir} already exists. Choose another --name, or use --append.")

    region = os.environ["AWS_REGION"]
    benchmark = Benchmark(region, os.environ["BUCKET_NAME"], os.environ["QUEUE_NAME"])
    if args.target == "local":
        scaler = DockerScaler(args.worker_cpus)
    else:
        scaler = EcsScaler(region, args.cluster, args.service)

    scaler.check_capacity(max(args.workers))
    benchmark.wait_until_queue_is_empty()
    environment = {
        "label": args.label or args.name,
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "clips": len(clips),
        "resolutions": args.resolutions,
        **scaler.describe(),
    }
    if args.append:
        check_can_append(results_dir, environment, args.workers)
    else:
        results_dir.mkdir(parents=True)
        (results_dir / "environment.json").write_text(json.dumps(environment, indent=2) + "\n", encoding="utf-8")
    clip_keys = benchmark.upload_clips(clips)

    try:
        for workers in args.workers:
            round_number = count_rounds(results_dir / "jobs.csv", workers) + 1
            print(f"=== {workers} worker(s), {len(clips)} jobs, round {round_number}", flush=True)
            scaler.scale_to(workers)
            benchmark.wait_until_queue_is_empty()
            clip_names = benchmark.send_jobs(clip_keys, args.resolutions)
            results = benchmark.wait_for_jobs(list(clip_names), args.timeout)
            append_rows(results_dir / "jobs.csv", build_rows(workers, round_number, clip_names, results))
    finally:
        # Always runs, even after an error: on AWS, forgotten workers cost money
        scaler.finish()

    analyze([results_dir], results_dir / "graph.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
