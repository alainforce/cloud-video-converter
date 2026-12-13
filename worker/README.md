# worker/

Conversion worker. It runs in a loop: receive a job from SQS, download the
video from S3, convert it with FFmpeg, upload the results, then delete the
message.

| File | What it does |
|---|---|
| `worker.py` | The main loop and the steps of one job |
| `converter.py` | Runs FFmpeg (no AWS code) |
| `heartbeat.py` | Keeps the message hidden while a job is running |
| `config.py` | Settings from environment variables |

Files written to `output/<job_id>/`:

- `started.json`: written first, when a worker takes the job
- `<name>_<height>p.mp4`: one per resolution
- `done.json`: written last, so if it exists, all the videos exist too. It also
  holds the worker name and the timings used by the benchmark.
- `failed.json`: written after the last failed attempt, with the error

## Reliability

- **Crash:** the message is deleted only after success. If a worker dies, the
  message reappears and another worker takes the job.
- **Long videos:** the heartbeat renews the visibility timeout (300 s) every
  60 s, so a second worker does not start the same job.
- **Same job twice:** SQS can deliver a message more than once. The output names
  depend only on the job, so a second run replaces the same files.
- **Broken videos:** after 3 failed attempts, the worker writes `failed.json` and
  SQS moves the message to the dead-letter queue. If the worker itself crashes
  during the last attempt, nobody can write `failed.json`: the message is still in
  the dead-letter queue, but the status stays "processing".

Optional settings: `VISIBILITY_TIMEOUT_SECONDS` (300), `HEARTBEAT_SECONDS` (60),
`RETRY_DELAY_SECONDS` (30).
