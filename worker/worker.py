"""
Conversion worker: takes jobs from the SQS queue and converts the videos.

For each job:
  1. receive the message         (SQS hides it from the other workers)
  2. download the video from S3
  3. convert it with FFmpeg and upload each result to output/<job_id>/
  4. write output/<job_id>/done.json
  5. delete the message          (only now is the job really finished)

If anything goes wrong before step 5, the message reappears and the job is
tried again. After 3 attempts, SQS moves it to the dead-letter queue.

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

def process_job(job: dict) -> None:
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

    # The temporary folder is deleted at the end, even after an error
    with tempfile.TemporaryDirectory() as temp_dir:
        input_path = Path(temp_dir) / PurePosixPath(job["s3_key"]).name
        s3.download_file(config.BUCKET_NAME, job["s3_key"], str(input_path))

        for height in job["resolutions"]:
            output_path, seconds = convert_video(input_path, height, Path(temp_dir) / "output")
            output_key = f"{output_prefix}/{output_path.name}"
            s3.upload_file(str(output_path), config.BUCKET_NAME, output_key,
                           ExtraArgs={"ContentType": "video/mp4"})
            output_files.append(output_key)
            conversion_seconds[f"{height}p"] = round(seconds, 2)
            logger.info("job %s: %dp converted in %.2f s", job_id, height, seconds)

    # Written last: if done.json exists, every output file exists too
    write_json(done_key, {
        "job_id": job_id,
        "files": output_files,
        "worker": WORKER_NAME,
        "uploaded_at": job["uploaded_at"],
        "started_at": started_at,
        "finished_at": current_time(),
        "conversion_seconds": conversion_seconds,
    })


# ---------- The queue ----------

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


def handle_message(queue_url: str, message: dict) -> None:
    """Process one message, and delete it only if everything worked."""
    global job_in_progress
    receipt_handle = message["ReceiptHandle"]
    logger.info("received message (attempt %s): %s",
                message["Attributes"]["ApproximateReceiveCount"], message["Body"])
    try:
        job_in_progress = True
        with Heartbeat(sqs, queue_url, receipt_handle,
                       timeout=config.VISIBILITY_TIMEOUT_SECONDS, interval=config.HEARTBEAT_SECONDS):
            process_job(json.loads(message["Body"]))
        sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
        logger.info("job finished, message deleted")
    except Exception:
        logger.exception("job failed, it can be retried in %d s", config.RETRY_DELAY_SECONDS)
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
                queue_url = sqs.get_queue_url(QueueName=config.QUEUE_NAME)["QueueUrl"]
            message = receive_message(queue_url)
            if message and stop_requested:
                give_back_message(queue_url, message["ReceiptHandle"], 0)
            elif message:
                handle_message(queue_url, message)
        except (BotoCoreError, ClientError) as error:
            # For example, the queue doesn't exist yet or the network is down
            logger.error("AWS error, trying again in 5 s: %s", error)
            time.sleep(5)

    logger.info("worker stopped")


if __name__ == "__main__":
    main()
