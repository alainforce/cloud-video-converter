"""
All the settings of the API, read from environment variables.

On the laptop, the variables come from the .env file in the project root.
In a container there is no .env file: Docker sets the variables directly.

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

# Rules for the uploads
ALLOWED_EXTENSIONS = {".mp4", ".mov", ".mkv"}
ALLOWED_RESOLUTIONS = [240, 360, 480, 720, 1080]
DEFAULT_RESOLUTIONS = [480, 720]
