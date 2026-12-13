# api/

FastAPI upload service. It stores uploaded videos in S3 and puts conversion
jobs on the SQS queue. It never converts anything itself.

| Endpoint | What it does |
|---|---|
| `GET /health` | Returns `{"status": "ok"}` |
| `POST /videos` | Uploads a video (`.mp4`, `.mov`, `.mkv`) to `input/<job_id>/` and queues a job. Optional `resolutions` (default 480 and 720). |
| `GET /videos/{job_id}` | Returns `queued`, `processing`, `done` with the list of converted files, or `failed` with the error |

It normally runs in Docker (`docker compose up -d`). To run it without Docker, from the project root:

```
pip install -r api/requirements.txt
uvicorn main:app --app-dir api --port 8000
```

Then open http://localhost:8000/docs to try it in the browser.
