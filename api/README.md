# api/

FastAPI upload service (Step 3).

It will receive a video from the user, store it in Amazon S3 (`input/` prefix)
and send a conversion job message to Amazon SQS.
