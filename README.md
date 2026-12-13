# Cloud Video Converter

A cloud-based video conversion service built on AWS for the *Bulut Bilişim*
(Cloud Computing) course at Samsun Üniversitesi. A user uploads a video, which
is stored in Amazon S3. A conversion job is placed on an Amazon SQS queue, and
container-based workers running FFmpeg pick up jobs from the queue, convert the
video to several resolutions (e.g. 480p and 720p), and save the results back to
S3. The main experiment measures how the total processing time changes as the
number of workers increases.

## Amaç / Goal

## Architecture

## Cloud services

## Setup

Local development runs against [Floci](https://github.com/floci-io/floci), a
local AWS emulator, so no AWS account is needed.

**You need:** Git, Python 3.12, Docker Desktop, FFmpeg and (for the checks) AWS CLI v2.
The commands below are for Windows PowerShell.

1. Install the Python libraries:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt -r api/requirements.txt
   ```

2. Create the settings file, start the emulator, then create the bucket and queues:

   ```powershell
   Copy-Item .env.example .env
   docker compose up -d --wait
   python scripts/setup_local_aws.py
   ```

3. Start the API and open http://localhost:8000/docs:

   ```powershell
   uvicorn main:app --app-dir api --port 8000
   ```

4. Create a test video to upload:

   ```powershell
   python scripts/make_test_video.py
   ```

5. Check the result in a second terminal. Counting messages does not consume them:

   ```powershell
   $env:AWS_ACCESS_KEY_ID = "test"; $env:AWS_SECRET_ACCESS_KEY = "test"
   $env:AWS_DEFAULT_REGION = "eu-central-1"
   aws s3 ls s3://cloud-video-converter-videos --recursive --endpoint-url http://localhost:4566
   aws sqs get-queue-attributes --endpoint-url http://localhost:4566 `
     --queue-url http://localhost:4566/000000000000/video-jobs `
     --attribute-names ApproximateNumberOfMessages
   ```

Stop the emulator with `docker compose down`. Add `-v` to also delete its data.

## Results

## Cost

## AI usage statement
