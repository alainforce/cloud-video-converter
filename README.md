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

1. Install the Python libraries used by the helper scripts:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. Create the settings file and start the emulator, the API and one worker.
   The first build downloads FFmpeg, so it can take several minutes:

   ```powershell
   Copy-Item .env.example .env
   docker compose up -d --build --wait
   ```

3. Create the bucket and the queues:

   ```powershell
   python scripts/setup_local_aws.py
   ```

4. Create a test video, then upload it at http://localhost:8000/docs (`POST /videos`).
   Follow the job with `GET /videos/{job_id}`: `queued` → `processing` → `done`.

   ```powershell
   python scripts/make_test_video.py
   ```

5. Look at the files and the queue. Counting messages does not consume them:

   ```powershell
   $env:AWS_ACCESS_KEY_ID = "test"; $env:AWS_SECRET_ACCESS_KEY = "test"
   $env:AWS_DEFAULT_REGION = "eu-central-1"
   aws s3 ls s3://cloud-video-converter-videos --recursive --endpoint-url http://localhost:4566
   aws sqs get-queue-attributes --endpoint-url http://localhost:4566 `
     --queue-url http://localhost:4566/000000000000/video-jobs `
     --attribute-names ApproximateNumberOfMessages
   ```

Useful commands:

```powershell
docker compose logs -f worker              # watch the workers
docker compose up -d --scale worker=4      # run 4 workers
docker compose down                        # stop everything (add -v to delete the data)
```

## Results

### Local rehearsal (laptop)

The final measurement will run on AWS Fargate. Before that, the same benchmark
was run on a laptop, to test the method and to see the effect of shared CPUs.

- **Batch:** 20 clips of 22 to 36 seconds (10 minutes of 1080p film), converted to 480p
- **Computer:** Intel Core i7-12700H, 14 cores / 20 threads, all available to Docker
- **Total time:** from the start of the first job to the end of the last job

![Total time and speedup for 1, 2, 4 and 8 workers](experiments/results/local-comparison.png)

| Workers | No CPU limit: time | Speedup | 1 CPU per worker: time | Speedup |
|---:|---:|---:|---:|---:|
| 1 | 113.9 s | 1.00× | 1090.1 s | 1.00× |
| 2 | 96.4 s | 1.18× | 627.0 s | 1.74× |
| 4 | 91.9 s | 1.24× | 366.9 s | 2.97× |
| 8 | 87.4 s | 1.30× | 209.1 s | 5.21× |

**Without a CPU limit, more workers barely help.** FFmpeg uses many threads, so a
single worker already uses most of the processor. With 8 workers, the average job
takes 30.9 s instead of 5.7 s, because the workers share the same cores.

**With 1 CPU per worker, each new worker adds computing power,** and 8 workers are
5.2 times faster. Two effects keep the result below the ideal 8 times:

1. **Uneven end of the batch.** 20 jobs cannot be divided equally between 8 workers,
   and the clips have different lengths. Some workers finish early and wait, so the
   workers are busy only 80% of the time.
2. **Slower jobs.** The average job takes 67.0 s instead of 54.5 s. The containers
   still share one physical processor: its memory, its power limit, and its two
   kinds of cores (fast and efficient).

Together they explain the number: 8 × 0.80 × (54.5 / 67.0) ≈ 5.2.

S3 and the queue are not the bottleneck here: every download and every upload took
less than 0.4 s. This can be different on AWS, where the files cross a real network.

This is why the final measurement uses Fargate: each task gets its own CPU share,
instead of competing for the processor of one laptop.

### AWS Fargate

*To be measured.*

## Cost

## Credits

The benchmark uses clips from *Big Buck Bunny*, © 2008 Blender Foundation,
[www.bigbuckbunny.org](https://www.bigbuckbunny.org), licensed under
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). The film was cut into
clips and converted to lower resolutions. The videos are not part of this repository.

## AI usage statement
