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
            workers[Workers<br/>Python + FFmpeg<br/>1 to 8 containers]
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

**Adding workers makes the batch much faster: on AWS Fargate, 8 workers finished 20 videos
in 2.3 minutes instead of 16.** With equal processors, the speedup was close to ideal up to
4 workers (3.7 times). With more workers, part of the time is lost at the end of the batch,
when some workers have no job left.

### AWS Fargate (main result)

- **Batch:** 20 clips of 22 to 36 seconds (10 minutes of 1080p film), converted to 480p
- **Workers:** 1, 2, 4, 6 and 8 containers, each with 1 vCPU and 2 GB of memory
- **Method:** the workers are ready first, then all the jobs are sent at once. Only the
  workers run on Fargate: the API is off, and the laptop sends the jobs.
- **Total time:** from the start of the first job to the end of the last job
- **Two rounds:** every number of workers was measured twice, on 14 December 2026. All 200
  jobs succeeded at the first attempt.

![Total time and speedup on the laptop and on Fargate](experiments/results/laptop-vs-fargate.png)

| Workers | Laptop | Speedup | Fargate round 1 | Speedup | Fargate round 2 | Speedup | Fargate average |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1090.1 s | 1.00× | 987.0 s | 1.00× | 971.2 s | 1.00× | 979.1 s |
| 2 | 627.0 s | 1.74× | 516.9 s | 1.91× | 299.8 s * | 3.24× | 408.4 s |
| 4 | 366.9 s | 2.97× | 266.8 s | 3.70× | 196.2 s * | 4.95× | 231.5 s |
| 6 | 273.4 s | 3.99× | 210.2 s | 4.69× | 155.8 s * | 6.23× | 183.0 s |
| 8 | 209.1 s | 5.21× | 142.1 s * | 6.94× | 128.6 s * | 7.55× | 135.4 s |

\* One of the workers had a much faster processor (hollow points in the graph).

**Why are the two rounds so different?** AWS chooses the machine for every container, and
"1 vCPU" does not always mean the same processor. The workers record their CPU model. Most
of them had an Intel Xeon 8259CL. In the runs marked with *, one worker had a newer Xeon
6975P-C, which converted the same clips 2.3 times faster. It also took more jobs: with 2
workers in round 2, it did 14 of the 20. That is how 2 workers could be 3.2 times faster
than 1 slower worker.

So the average is not a fair measure of scaling, because it mixes two effects. The fair
comparison is between equal processors: **round 1 with 1, 2, 4 and 6 workers.**

**Workers on Fargate do not slow each other down.** On the same CPU model, an average job
took between 49 and 50 seconds, with 1 worker as well as with 8. On the laptop, it went
from 54.5 to 67.0 seconds, because all the workers share one physical processor.

**Then why is the speedup not perfect?** Because of the uneven end of the batch. 20 jobs
cannot be divided equally between 6 workers, and the clips have different lengths. With 6
workers in round 1, the workers were busy only 80% of the time. This explains the number:
6 × 0.80 (busy) × 49.3 / 50.5 (job time) ≈ 4.7.

A simulation with the measured job times (20,000 random orders, equal processors,
[`simulate.py`](experiments/simulate.py)) shows
what to expect for this batch: about 1.95×, 3.7×, 5.2× and 6.6× with 2, 4, 6 and 8 workers.
With more videos in the batch, the uneven end would matter less.

**S3 and SQS are not the bottleneck.** No download took longer than 0.25 s and no upload
longer than 0.15 s, with up to 8 workers at the same time.

**Limits of this measurement:** there are only two rounds, and no run with 8 workers had
equal processors. The 6.94× and 7.55× are therefore slightly better than 8 equal workers
would be.

### Local rehearsal (laptop)

Before the measurement on AWS, the same benchmark was run on a laptop, to test the
method and to see the effect of shared CPUs.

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

This is why the main measurement uses Fargate: each container gets its own CPU share,
instead of competing for the processor of one laptop.

## Cost

*Estimated from the running time of the containers and the AWS prices. The amount on the AWS
bill will be added when it is available.*

Prices for Frankfurt (`eu-central-1`), from the AWS price list of 10 December 2026:

| One running worker | Price per hour |
|---|---:|
| 1 vCPU | $0.04656 |
| 2 GB of memory (2 × $0.00511) | $0.01022 |
| Public IPv4 address | $0.00500 |
| **Total** | **$0.06178** |

**The benchmark cost about $0.21.** The containers ran for 3.4 hours in total: 2.7 hours
during the measurements, and the rest while starting, stopping and waiting. Storage costs
very little: about 1 GB of videos in S3, and 0.3 GB of Docker images in ECR ($0.10 per GB
per month).

**More workers are faster, but hardly more expensive.** Four workers cost 4 times more per
minute, but they finish much sooner. With equal processors (round 1):

| Workers | Total time | Cost of the batch |
|---:|---:|---:|
| 1 | 987.0 s | $0.0169 |
| 2 | 516.9 s | $0.0177 |
| 4 | 266.8 s | $0.0183 |
| 6 | 210.2 s | $0.0216 |

Four workers are 3.7 times faster for only 8% more money. With 6 workers, the waiting time
at the end makes the batch 28% more expensive.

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
| Infrastructure | Wrote the Docker files and the CloudFormation template | Created the AWS resources and uploaded the images myself. Chose the local emulator, CloudFormation, and an API that only my IP address can open |
| Tests and benchmark | Wrote the benchmark, ran the tests and the measurements on the laptop and on AWS, and drew the graphs | Decided what to measure: the videos, the worker counts and the 1 vCPU limit |
| Report | Drafted the text and the diagram | Gave the required content |

The measurements are real: they come from the result files in
[`experiments/results/`](experiments/results), not from the AI.
