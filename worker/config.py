"""
All the settings of the worker, read from environment variables.

AWS_ENDPOINT_URL and the AWS credentials are not here on purpose:
boto3 reads those environment variables by itself.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Copy .env into the environment variables (does nothing if the file is missing)
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def read_required(name: str) -> str:
    """Return an environment variable, or stop at startup if it is missing."""
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Environment variable {name} is not set (see .env.example)")
    return value


AWS_REGION = read_required("AWS_REGION")
BUCKET_NAME = read_required("BUCKET_NAME")
QUEUE_NAME = read_required("QUEUE_NAME")

# A message we receive is hidden from the other workers for this long...
VISIBILITY_TIMEOUT_SECONDS = int(os.getenv("VISIBILITY_TIMEOUT_SECONDS", "300"))
# ...and while we work on it, we renew that time again and again
HEARTBEAT_SECONDS = int(os.getenv("HEARTBEAT_SECONDS", "60"))
# After a failed job, wait this long before it can be tried again
RETRY_DELAY_SECONDS = int(os.getenv("RETRY_DELAY_SECONDS", "30"))

if HEARTBEAT_SECONDS >= VISIBILITY_TIMEOUT_SECONDS:
    raise RuntimeError("HEARTBEAT_SECONDS must be smaller than VISIBILITY_TIMEOUT_SECONDS")
