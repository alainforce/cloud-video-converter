"""
Conversion worker: takes jobs from the SQS queue and converts the videos.

For each job:
  1. receive the message         (SQS hides it from the other workers)
  2. download the video from S3
  3. convert it with FFmpeg and upload each result to output/<job_id>/
  4. write output/<job_id>/done.json
  5. delete the message          (only now is the job really finished)

If anything goes wrong before step 5, the message reappears and the job is
tried again. After the last attempt, the worker writes failed.json and SQS
moves the message to the dead-letter queue.

Run (from the project root):
    python worker/worker.py
"""

import json
import logging
import signal
import socket
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import boto3
from botocore.exceptions import BotoCoreError, ClientError

import config
from converter import convert_video
from heartbeat import Heartbeat

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("worker")
logging.getLogger("botocore").setLevel(logging.WARNING)  # hide boto3's startup messages

# In Docker this is the container id, so we can see which worker did which job
WORKER_NAME = socket.gethostname()

# How long one "any job yet?" request waits for an answer (long polling). It must stay
# below the 10 s that Docker gives us to stop, see stop_worker().
POLL_SECONDS = 5

# Used to stop cleanly, see stop_worker()
stop_requested = False
job_in_progress = False

# boto3 reads AWS_ENDPOINT_URL and the credentials from the environment
s3 = boto3.client("s3", region_name=config.AWS_REGION)
sqs = boto3.client("sqs", region_name=config.AWS_REGION)


def read_processor_name() -> str:
    """Return the CPU model. AWS chooses the machine, so it can differ between workers."""
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass  # not on Linux
    return "unknown"


def current_time() -> str:
    """Return the current UTC time as text."""
    return datetime.now(timezone.utc).isoformat()


# ---------- S3 helpers ----------

def object_exists(key: str) -> bool:
    """Return True if this exact object is in the bucket."""
    response = s3.list_objects_v2(Bucket=config.BUCKET_NAME, Prefix=key, MaxKeys=1)
    return any(item["Key"] == key for item in response.get("Contents", []))


def write_json(key: str, data: dict) -> None:
    """Save a small JSON file in the bucket."""
    s3.put_object(Bucket=config.BUCKET_NAME, Key=key, Body=json.dumps(data, indent=2),
                  ContentType="application/json")


# ---------- The job itself ----------

def process_job(job: dict, received_at: str, attempt: int) -> None:
    """
    Convert one video to all the requested resolutions.

    Idempotent: the output names depend only on the job, so running the same
    job twice replaces the files with the same files. It never adds copies.
    """
    job_id = job["job_id"]
    output_prefix = f"output/{job_id}"
    done_key = f"{output_prefix}/done.json"

    # A worker may have finished the job and crashed just before deleting the message
    if object_exists(done_key):
        logger.info("job %s: already done, skipping", job_id)
        return

    started_at = current_time()
    write_json(f"{output_prefix}/started.json", {"worker": WORKER_NAME, "started_at": started_at})

    output_files = []
    conversion_seconds = {}
    upload_seconds = 0.0

    # The temporary folder is deleted at the end, even after an error
    with tempfile.TemporaryDirectory() as temp_dir:
        input_path = Path(temp_dir) / PurePosixPath(job["s3_key"]).name
        download_start = time.perf_counter()
        s3.download_file(config.BUCKET_NAME, job["s3_key"], str(input_path))
        download_seconds = time.perf_counter() - download_start

        for height in job["resolutions"]:
            output_path, seconds = convert_video(input_path, height, Path(temp_dir) / "output")
            output_key = f"{output_prefix}/{output_path.name}"
            upload_start = time.perf_counter()
            s3.upload_file(str(output_path), config.BUCKET_NAME, output_key,
                           ExtraArgs={"ContentType": "video/mp4"})
            upload_seconds += time.perf_counter() - upload_start
            output_files.append(output_key)
            conversion_seconds[f"{height}p"] = round(seconds, 2)
            logger.info("job %s: %dp converted in %.2f s", job_id, height, seconds)

    # Written last: if done.json exists, every output file exists too.
    # The benchmark reads the times from here.
    write_json(done_key, {
        "job_id": job_id,
        "files": output_files,
        "worker": WORKER_NAME,
        "processor": read_processor_name(),
        "attempt": attempt,
        "uploaded_at": job["uploaded_at"],
        "received_at": received_at,
        "started_at": started_at,
        "finished_at": current_time(),
        "download_seconds": round(download_seconds, 2),
        "conversion_seconds": conversion_seconds,
        "upload_seconds": round(upload_seconds, 2),
    })


def write_failure(job: dict, attempt: int, error: Exception) -> None:
    """Save why a job failed for good, so the API can tell the user."""
    write_json(f"output/{job['job_id']}/failed.json", {
        "job_id": job["job_id"],
        "worker": WORKER_NAME,
        "attempts": attempt,
        "failed_at": current_time(),
        "error": str(error).strip()[:1000],
    })


# ---------- The queue ----------

def get_max_attempts(queue_url: str) -> int | None:
    """Read from the queue how many attempts a job gets (None if there is no limit)."""
    response = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["RedrivePolicy"])
    redrive_policy = response.get("Attributes", {}).get("RedrivePolicy")
    return int(json.loads(redrive_policy)["maxReceiveCount"]) if redrive_policy else None


def receive_message(queue_url: str) -> dict | None:
    """Wait a few seconds for a message (long polling). Return None if there is none."""
    response = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=1,
        WaitTimeSeconds=POLL_SECONDS,
        VisibilityTimeout=config.VISIBILITY_TIMEOUT_SECONDS,
        MessageSystemAttributeNames=["ApproximateReceiveCount"],
    )
    messages = response.get("Messages", [])
    return messages[0] if messages else None


def give_back_message(queue_url: str, receipt_handle: str, delay_seconds: int) -> None:
    """Make the message visible again after a delay, instead of after the full timeout."""
    sqs.change_message_visibility(QueueUrl=queue_url, ReceiptHandle=receipt_handle,
                                  VisibilityTimeout=delay_seconds)


def handle_message(queue_url: str, message: dict, max_attempts: int | None) -> None:
    """Process one message, and delete it only if everything worked."""
    global job_in_progress
    received_at = current_time()
    receipt_handle = message["ReceiptHandle"]
    attempt = int(message["Attributes"]["ApproximateReceiveCount"])
    logger.info("received message (attempt %d): %s", attempt, message["Body"])
    job = None
    try:
        job_in_progress = True
        with Heartbeat(sqs, queue_url, receipt_handle,
                       timeout=config.VISIBILITY_TIMEOUT_SECONDS, interval=config.HEARTBEAT_SECONDS):
            job = json.loads(message["Body"])
            process_job(job, received_at, attempt)
        sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
        logger.info("job finished, message deleted")
    except Exception as error:
        logger.exception("job failed (attempt %d of %s)", attempt, max_attempts)
        # On the last attempt, tell the user. SQS then moves the message to the
        # dead-letter queue by itself, the next time a worker asks for a job.
        if job and max_attempts and attempt >= max_attempts:
            write_failure(job, attempt, error)
        give_back_message(queue_url, receipt_handle, config.RETRY_DELAY_SECONDS)
    except SystemExit:
        # We were asked to stop in the middle of a job: let another worker take it now
        logger.info("stopping: giving the job back to the queue")
        give_back_message(queue_url, receipt_handle, 0)
        raise
    finally:
        job_in_progress = False


def stop_worker(signal_number, frame) -> None:
    """
    Called when Docker asks the container to stop (SIGTERM).

    During a job: stop now, and handle_message() gives the job back.
    While waiting for a job: let the current request finish first. SQS could still
    answer it, and that message would stay hidden with nobody working on it.
    """
    global stop_requested
    logger.info("stop requested")
    stop_requested = True
    if job_in_progress:
        sys.exit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, stop_worker)
    logger.info("worker %s started", WORKER_NAME)

    queue_url = None
    while not stop_requested:
        try:
            if queue_url is None:
                url = sqs.get_queue_url(QueueName=config.QUEUE_NAME)["QueueUrl"]
                max_attempts = get_max_attempts(url)
                queue_url = url
            message = receive_message(queue_url)
            if message and stop_requested:
                give_back_message(queue_url, message["ReceiptHandle"], 0)
            elif message:
                handle_message(queue_url, message, max_attempts)
        except (BotoCoreError, ClientError) as error:
            # For example, the queue doesn't exist yet or the network is down
            logger.error("AWS error, trying again in 5 s: %s", error)
            time.sleep(5)

    logger.info("worker stopped")


if __name__ == "__main__":
    main()
