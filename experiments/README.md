# experiments/

The main experiment: convert the same batch of videos with different numbers of
workers, and compare the total processing time.

| File | What it does |
|---|---|
| `run_benchmark.py` | Starts the workers, sends the jobs, waits, saves `jobs.csv` |
| `scalers.py` | Changes the number of workers (Docker Compose or ECS Fargate) |
| `analyze.py` | Computes the speedup (`summary.csv`) and draws the graph |
| `simulate.py` | Estimates the speedup of this batch with perfectly equal workers |
| `results/` | One folder per measurement |

## Run it locally

Start the local environment first (see *Kurulum* in the main README), then:

```powershell
pip install -r experiments/requirements.txt
python scripts/make_benchmark_clips.py      # downloads 263 MB, only once
python experiments/run_benchmark.py --name my-test --worker-cpus 1 --resolutions 480
```

`--worker-cpus 1` gives every worker one CPU, like a small Fargate task. The default
(0) means no limit. Keep the computer plugged in and don't use it for heavy work.

The default is 1, 2, 4, 6 and 8 workers. To add another count to an existing measurement,
with exactly the same settings:

```powershell
python experiments/run_benchmark.py --name my-test --worker-cpus 1 --resolutions 480 --workers 10 --append
```

If the count was already measured, `--append` adds a second round, and `summary.csv`
contains the average.

## Run it on AWS

Follow step 4 of [infra/README.md](../infra/README.md). The script changes the desired
count of the ECS service, and sets it back to 0 at the end, even after an error. It
refuses to start more workers than the Fargate quota allows (30 vCPUs).

## Compare several measurements in one graph

```powershell
python experiments/analyze.py experiments/results/local-no-limit experiments/results/local-1cpu --output experiments/results/local-comparison.png
```

`--max-workers 6` leaves larger worker counts out of the graph. `--split-rounds` draws every
round as its own line. Hollow points mean that the workers had different CPU models.

## Method

- All the workers are ready and waiting **before** the jobs are sent, so the time to
  start the containers is not measured.
- All the jobs are sent at once, with new job ids in every run.
- Total time (makespan) = start of the first job to end of the last job. The times
  come from the workers (`done.json`), not from the script that waits.
- If one job fails, the whole run is refused.
- Before each run, the script waits until the queue is empty. On AWS, the message counters
  can be a minute late, so it checks for up to 3 minutes before it gives up.
