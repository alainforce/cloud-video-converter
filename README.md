# Cloud Video Converter

A cloud-based video conversion service built on AWS for the *Bulut Bilişim*
(Cloud Computing) course at Samsun Üniversitesi. A user uploads a video, which
is stored in Amazon S3. A conversion job is placed on an Amazon SQS queue, and
container-based workers running FFmpeg pick up jobs from the queue, convert the
video to several resolutions (e.g. 480p and 720p), and save the results back to
S3. The main experiment measures how the total processing time changes as the
number of workers increases.

## Amaç / Goal

Converting video is slow work: one 30-second clip can keep a CPU core busy for about a
minute. If a web server did this itself, users would wait, and a few uploads at the same
time would block it.

This project separates the two jobs. The API only receives the video and answers
immediately. The conversion happens later, in separate containers called *workers*. When
there is more work, we start more workers.

The main question is: **how much faster does a batch of videos finish when we add workers,
and why is it not perfectly proportional?** The answer is in [Results](#results).

## Architecture

```mermaid
flowchart LR
    user([User])
    subgraph aws [AWS]
        subgraph fargate [ECS Fargate]
            api[API<br/>FastAPI]
            workers[Workers<br/>Python + FFmpeg<br/>1 to 6 containers]
        end
        s3[(S3 bucket<br/>input/ and output/)]
        sqs[[SQS queue<br/>video-jobs]]
        dlq[[Dead-letter queue<br/>video-jobs-dlq]]
        ecr[ECR<br/>Docker images]
    end
    user -- "1. upload" --> api
    api -- "2. save the video" --> s3
    api -- "3. add a job" --> sqs
    sqs -- "4. take a job" --> workers
    workers <-- "5. read the original,<br/>save the results" --> s3
    sqs -. "after 3 failed attempts" .-> dlq
    ecr -. "images" .-> fargate
```

1. The user uploads a video to the API and immediately receives a `job_id`.
2. The API saves the video in S3, under `input/<job_id>/`.
3. The API puts a small message on the queue: which video, and which resolutions.
4. A free worker takes the message. The API and the workers never talk to each other directly.
5. The worker downloads the video, converts it with FFmpeg and saves the results under
   `output/<job_id>/`. It writes `done.json` last, and only then deletes the message.

The user asks for the status with `GET /videos/{job_id}`. The API looks at the files in
S3 and answers `queued`, `processing`, `done` or `failed`.

### What happens when something breaks?

- **A worker crashes.** SQS does not delete a message when a worker takes it. It hides the
  message for 5 minutes (*visibility timeout*). If the worker never deletes it, the message
  appears again and another worker takes the job. No job is lost.
- **A conversion takes longer than 5 minutes.** The worker renews the timeout every minute
  (*heartbeat*), so no other worker starts the same job.
- **The same job still runs twice.** The output names depend only on the `job_id`, so the
  second run replaces the files with the same files (*idempotent* job).
- **A video is broken.** After 3 failed attempts, the worker writes `failed.json` with the
  reason, and SQS moves the message to the dead-letter queue. It no longer blocks other jobs.
- **Known limitation:** if a worker *crashes* during the third attempt, nobody writes
  `failed.json`, and the status stays `processing`.

## Cloud services

| Service | What it does here | Why this one |
|---|---|---|
| **S3** | Stores the original and converted videos | Made for large files, and all the workers can reach it |
| **SQS** | Holds the waiting jobs | No server to manage, and the retry rules are built in |
| **ECS Fargate** | Runs the API and the workers | Every container gets its own CPU share, and there are no servers to manage |
| **ECR** | Stores the Docker images | Fargate downloads them from there |
| **IAM** | Gives each container its permissions | No AWS keys in the code or in the containers |
| **CloudWatch Logs** | Keeps the output of the containers | The containers disappear, the logs stay |
| **CloudFormation** | Creates and deletes everything above | One file, [`infra/template.yml`](infra/template.yml) |

**Why not one EC2 server?** On one small server, all the workers would share the same CPU,
and more workers would not be faster. The [local test](#local-rehearsal-laptop) shows this effect.

### Security

- The bucket is private, and all public access is blocked.
- Each container can do only what it needs. For example, the API can add jobs but cannot
  delete them, and a worker can read `input/` but cannot write there.
- Nobody can connect to a worker. The API accepts only one IP address, because it has no
  login. It uses HTTP without encryption, which is acceptable for this demo but not for
  real users.
- No keys are stored in the code or in the Git history.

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

To run the system on real AWS, follow [infra/README.md](infra/README.md).

## Results

### Local rehearsal (laptop)

The final measurement will run on AWS Fargate. Before that, the same benchmark
was run on a laptop, to test the method and to see the effect of shared CPUs.

- **Batch:** 20 clips of 22 to 36 seconds (10 minutes of 1080p film), converted to 480p
- **Computer:** Intel Core i7-12700H, 14 cores / 20 threads, all available to Docker
- **Total time:** from the start of the first job to the end of the last job

![Total time and speedup for 1 to 8 workers](experiments/results/local-comparison.png)

| Workers | No CPU limit: time | Speedup | 1 CPU per worker: time | Speedup |
|---:|---:|---:|---:|---:|
| 1 | 113.9 s | 1.00× | 1090.1 s | 1.00× |
| 2 | 96.4 s | 1.18× | 627.0 s | 1.74× |
| 4 | 91.9 s | 1.24× | 366.9 s | 2.97× |
| 6 | not measured | | 273.4 s | 3.99× |
| 8 | 87.4 s | 1.30× | 209.1 s | 5.21× |

**Without a CPU limit, more workers barely help.** FFmpeg uses many threads, so a
single worker already uses most of the processor. With 8 workers, the average job
takes 30.9 s instead of 5.7 s, because the workers share the same cores.

**With 1 CPU per worker, each new worker adds computing power,** and 8 workers are
5.2 times faster. Two effects keep the result below the ideal 8 times:

1. **Uneven end of the batch.** 20 jobs cannot be divided equally between 8 workers,
   and the clips have different lengths. Some workers finish early and wait, so the
   workers are busy only 80% of the time.
2. **Slower jobs.** With 8 workers, the average job takes 67.0 s instead of 54.5 s.
   The containers still share one physical processor: its memory, its power limit,
   and its two kinds of cores (fast and efficient).

Together they explain the numbers:

- 8 workers: 8 × 0.80 (busy) × 54.5 / 67.0 (slower jobs) ≈ 5.2
- 6 workers: 6 × 0.90 (busy) × 54.5 / 73.7 (slower jobs) ≈ 4.0

**How exact are these numbers?** The 6-worker run was added later the same day. As a check,
the 4-worker run was repeated just before it: 388.7 s instead of 366.9 s, so 6% slower.
Differences of this size are normal variation, and the true 6-worker result may be slightly
better than measured.

S3 and the queue are not the bottleneck here: every download and every upload took
less than 0.4 s. This can be different on AWS, where the files cross a real network.

This is why the final measurement uses Fargate: each task gets its own CPU share,
instead of competing for the processor of one laptop.

### AWS Fargate

*To be measured.* The plan:

- **1, 2, 4 and 6 workers with 1 vCPU each.** The account may use 6 Fargate vCPUs at the
  same time, so 6 workers is the maximum.
- **Only the workers run on Fargate.** The API is off and the laptop sends the jobs, so
  the workers get all 6 vCPUs.
- **The same 20 clips, also converted to 480p,** to compare with the laptop at the same
  worker counts.

**What to expect:** even if no job became slower, this batch could not be 6 times faster
with 6 workers. With the job times of the 1-worker laptop run, the uneven end of the batch
alone limits the speedup to about 5.5 times.

## Cost

*Estimate before the measurement. The real spending will be added afterwards.*

Prices for Frankfurt (`eu-central-1`), from the AWS price list of 10 December 2026:

| One running worker | Price per hour |
|---|---:|
| 1 vCPU | $0.04656 |
| 2 GB of memory (2 × $0.00511) | $0.01022 |
| Public IPv4 address | $0.00500 |
| **Total** | **$0.06178** |

On the laptop, the runs with 1, 2, 4 and 6 workers add up to 1.5 worker-hours, which would
cost about **$0.09** on Fargate. A Fargate vCPU may be slower: at half the speed, it would
be about $0.19.

More workers do not make the batch much more expensive: 6 workers cost 6 times more per
minute, but they finish sooner. Only their waiting time and the slower jobs cost extra.

Two choices keep the cost low: both services run 0 containers when they are not used, and
the containers have public addresses instead of a NAT gateway, which costs money every hour.

## Credits

The benchmark uses clips from *Big Buck Bunny*, © 2008 Blender Foundation,
[www.bigbuckbunny.org](https://www.bigbuckbunny.org), licensed under
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). The film was cut into
clips and converted to lower resolutions. The videos are not part of this repository.

## AI usage statement

I used **Claude Code** (Anthropic), an AI coding assistant that works inside the code
editor. This is how the work was divided:

| Part | What the AI did | What I did |
|---|---|---|
| Planning | Proposed the architecture and the order of the steps | Chose AWS, Python and FastAPI, and approved the plan of the main steps |
| Code (API, worker, scripts) | Wrote the code and its comments | Gave the requirements, for example the heartbeat, the idempotent outputs and the `failed` status |
| Infrastructure | Wrote the Docker files and the CloudFormation template | Chose the local emulator, CloudFormation, and an API that only my IP address can open |
| Tests and benchmark | Wrote the benchmark, ran the tests and local measurements, and drew the graphs | Decided what to measure: the videos, the worker counts and the 1 vCPU limit |
| Report | Drafted the text and the diagram | Gave the required content |

The measurements are real: they come from the result files in
[`experiments/results/`](experiments/results), not from the AI.
