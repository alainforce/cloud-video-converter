"""
Create the storage and queues the project needs:
  - one private S3 bucket      (videos go under input/<job_id>/ and output/<job_id>/)
  - one SQS dead-letter queue  (jobs that failed too many times)
  - one SQS job queue          (linked to the dead-letter queue)

Safe to run twice: things that already exist are kept.

Usage:
    python scripts/setup_local_aws.py              # local emulator (Floci)
    python scripts/setup_local_aws.py --real-aws   # REAL AWS, asks for confirmation
"""

import argparse
import json
import os
import sys
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# A job taken by a worker stays hidden from the others for this long (seconds)
VISIBILITY_TIMEOUT_SECONDS = 300
# After this many failed attempts, a job is moved to the dead-letter queue
MAX_RECEIVE_COUNT = 3


def read_setting(name: str) -> str:
    """Return a required environment variable, or stop with a clear message."""
    value = os.getenv(name)
    if not value:
        sys.exit(f"Error: {name} is not set. Copy .env.example to .env first.")
    return value


def check_target(use_real_aws: bool, region: str, names: list[str]) -> None:
    """Stop the script unless it is clear where the resources will be created."""
    endpoint_url = os.getenv("AWS_ENDPOINT_URL")

    if not use_real_aws:
        if not endpoint_url:
            sys.exit(
                "Refusing to run: AWS_ENDPOINT_URL is not set.\n"
                "Without it, boto3 talks to REAL AWS and would create real resources.\n"
                "  - For local work: set AWS_ENDPOINT_URL=http://localhost:4566 in .env\n"
                "  - For real AWS:   run this script again with --real-aws"
            )
        print(f"Target: local emulator at {endpoint_url}")
        return

    if endpoint_url:
        sys.exit(
            f"Refusing to run: --real-aws was given, but AWS_ENDPOINT_URL is still set to {endpoint_url}.\n"
            "Remove it from .env (and from your terminal) to reach real AWS."
        )

    print(f"Target: REAL AWS, region {region}")
    print(f"Will create: {', '.join(names)}")
    answer = input("Are you sure? This creates REAL AWS resources (yes/no) ")
    if answer.strip().lower() != "yes":
        sys.exit("Cancelled. Nothing was created.")


def create_private_bucket(s3, bucket_name: str, region: str) -> None:
    """Create the S3 bucket if needed, and block all public access to it."""
    options = {"Bucket": bucket_name}
    # AWS wants the region spelled out, except for us-east-1 where it is refused
    if region != "us-east-1":
        options["CreateBucketConfiguration"] = {"LocationConstraint": region}

    try:
        s3.create_bucket(**options)
        print(f"  bucket  {bucket_name}: created")
    except s3.exceptions.BucketAlreadyOwnedByYou:
        print(f"  bucket  {bucket_name}: already exists")

    s3.put_public_access_block(
        Bucket=bucket_name,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )


def create_queue(sqs, queue_name: str) -> str:
    """Create an SQS queue (or find the existing one) and return its URL."""
    # With only a name, create_queue returns the existing queue instead of failing
    queue_url = sqs.create_queue(QueueName=queue_name)["QueueUrl"]
    print(f"  queue   {queue_name}: ready")
    return queue_url


def get_queue_arn(sqs, queue_url: str) -> str:
    """Return the ARN (the unique AWS identifier) of a queue."""
    response = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])
    return response["Attributes"]["QueueArn"]


def configure_job_queue(sqs, queue_url: str, dlq_arn: str) -> None:
    """Set the visibility timeout and link the job queue to the dead-letter queue."""
    redrive_policy = {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": MAX_RECEIVE_COUNT}
    sqs.set_queue_attributes(
        QueueUrl=queue_url,
        Attributes={
            "VisibilityTimeout": str(VISIBILITY_TIMEOUT_SECONDS),
            "RedrivePolicy": json.dumps(redrive_policy),
        },
    )
    print(f"  visibility timeout: {VISIBILITY_TIMEOUT_SECONDS} s, "
          f"dead-letter queue after {MAX_RECEIVE_COUNT} failed attempts")


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the S3 bucket and SQS queues.")
    parser.add_argument("--real-aws", action="store_true",
                        help="create REAL AWS resources (asks for confirmation)")
    args = parser.parse_args()

    # Copy the settings from .env into the environment variables
    load_dotenv(PROJECT_ROOT / ".env")
    region = read_setting("AWS_REGION")
    bucket_name = read_setting("BUCKET_NAME")
    queue_name = read_setting("QUEUE_NAME")
    dlq_name = read_setting("DLQ_NAME")

    check_target(args.real_aws, region, [bucket_name, queue_name, dlq_name])

    s3 = boto3.client("s3", region_name=region)
    sqs = boto3.client("sqs", region_name=region)

    try:
        create_private_bucket(s3, bucket_name, region)
        # The dead-letter queue comes first, because the job queue points to it
        dlq_url = create_queue(sqs, dlq_name)
        queue_url = create_queue(sqs, queue_name)
        configure_job_queue(sqs, queue_url, get_queue_arn(sqs, dlq_url))
    except (BotoCoreError, ClientError) as error:
        print(f"Error: {error}")
        return 1

    print("Setup complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
