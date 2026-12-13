"""
Upload API: receives videos and queues the conversion jobs.

  GET  /health            is the API alive?
  POST /videos            upload a video -> S3, then a job message -> SQS
  GET  /videos/{job_id}   is the job done? which files are ready?

The API never converts anything itself. That is the worker's job.

Run (from the project root):
    uvicorn main:app --app-dir api --port 8000
"""

import json
import logging
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Annotated

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BeforeValidator

import config

logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="Cloud Video Converter API")

# boto3 reads AWS_ENDPOINT_URL and the credentials from the environment
s3 = boto3.client("s3", region_name=config.AWS_REGION)
sqs = boto3.client("sqs", region_name=config.AWS_REGION)


# ---------- Error handling ----------

@app.exception_handler(ClientError)
@app.exception_handler(BotoCoreError)
def handle_aws_error(request: Request, error: Exception) -> JSONResponse:
    """If S3 or SQS fails anywhere below, return a clean 500 instead of crashing."""
    logger.error("AWS error on %s %s: %s", request.method, request.url.path, error)
    return JSONResponse(
        status_code=500,
        content={"detail": "The storage or queue service failed. Please try again later."},
    )


# ---------- Helper functions ----------

def get_safe_filename(raw_name: str | None) -> str:
    """Remove any folder part from the file name, and check the extension."""
    filename = PurePosixPath((raw_name or "").replace("\\", "/")).name
    if PurePosixPath(filename).suffix.lower() not in config.ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(config.ALLOWED_EXTENSIONS))
        raise HTTPException(status_code=400, detail=f"Not a supported video file. Allowed: {allowed}")
    return filename


def split_commas(values: list[str]) -> list[str]:
    """Turn ["480,720"] into ["480", "720"], because the Swagger page sends lists that way."""
    return [part for value in values for part in value.split(",")]


def check_resolutions(resolutions: list[int]) -> list[int]:
    """Refuse unsupported resolutions, and remove duplicates."""
    for height in resolutions:
        if height not in config.ALLOWED_RESOLUTIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported resolution: {height}. Allowed: {config.ALLOWED_RESOLUTIONS}",
            )
    return sorted(set(resolutions))


@lru_cache
def get_queue_url() -> str:
    """Ask SQS for the queue's URL (only once, then remember the answer)."""
    return sqs.get_queue_url(QueueName=config.QUEUE_NAME)["QueueUrl"]


def send_job_message(job_id: str, s3_key: str, resolutions: list[int]) -> None:
    """Put one conversion job on the queue."""
    message = {
        "job_id": job_id,
        "s3_key": s3_key,
        "resolutions": resolutions,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }
    sqs.send_message(QueueUrl=get_queue_url(), MessageBody=json.dumps(message))


def read_json(key: str) -> dict:
    """Read a small JSON file from the bucket."""
    response = s3.get_object(Bucket=config.BUCKET_NAME, Key=key)
    return json.loads(response["Body"].read())


def list_keys(prefix: str) -> list[str]:
    """Return the names of the S3 objects that start with this prefix."""
    response = s3.list_objects_v2(Bucket=config.BUCKET_NAME, Prefix=prefix)
    return [item["Key"] for item in response.get("Contents", [])]


# ---------- Endpoints ----------
# These are normal functions ("def", not "async def") because boto3 blocks while
# it waits. FastAPI runs each one in its own thread, so requests don't wait in line.

@app.get("/health")
def health() -> dict:
    """Tell the caller that the API is running."""
    return {"status": "ok"}


@app.post("/videos")
def upload_video(
    file: Annotated[UploadFile, File(description="Video file (.mp4, .mov or .mkv)")],
    resolutions: Annotated[
        list[int], BeforeValidator(split_commas), Form(description="Heights to convert to")
    ] = config.DEFAULT_RESOLUTIONS,
) -> dict:
    """Store the video in S3, then queue a conversion job."""
    filename = get_safe_filename(file.filename)
    resolutions = check_resolutions(resolutions)

    job_id = str(uuid.uuid4())
    s3_key = f"input/{job_id}/{filename}"

    # upload_fileobj reads and sends the file piece by piece,
    # so even a 2 GB video never has to fit in memory
    s3.upload_fileobj(file.file, config.BUCKET_NAME, s3_key)

    # Only after the upload: a worker must never get a job whose video isn't there yet
    send_job_message(job_id, s3_key, resolutions)

    return {"job_id": job_id, "status": "queued"}


@app.get("/videos/{job_id}")
def get_video_status(job_id: uuid.UUID) -> dict:
    """
    Say how far the job is, and list the converted files once it is done.

    The worker writes started.json first, then done.json (or failed.json after
    the last attempt) at the very end. So:
    done.json -> "done", failed.json -> "failed", any other output -> "processing",
    nothing -> "queued".
    """
    output_prefix = f"output/{job_id}/"
    output_keys = list_keys(output_prefix)

    if f"{output_prefix}done.json" in output_keys:
        videos = [key for key in output_keys if not key.endswith(".json")]
        return {"job_id": str(job_id), "status": "done", "files": videos}

    if f"{output_prefix}failed.json" in output_keys:
        error = read_json(f"{output_prefix}failed.json")["error"]
        return {"job_id": str(job_id), "status": "failed", "files": [], "error": error}

    if output_keys:
        return {"job_id": str(job_id), "status": "processing", "files": []}

    if not list_keys(f"input/{job_id}/"):
        raise HTTPException(status_code=404, detail="Unknown job_id")

    return {"job_id": str(job_id), "status": "queued", "files": []}
