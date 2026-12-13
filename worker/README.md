# worker/

SQS + FFmpeg worker (Step 4).

Each worker runs in a Docker container in a loop: receive a job from SQS,
download the video from S3, convert it with FFmpeg to several resolutions,
upload the results to S3 (`output/` prefix), then delete the message.
