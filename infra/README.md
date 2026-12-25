# infra/

`template.yml` describes every AWS resource of the project. CloudFormation creates
them all with one command, and deletes them all with one command.

The commands are for Windows PowerShell, from the project folder. Region: `eu-central-1`.

## Before the first deployment

1. Set a budget alert: AWS console → *Billing* → *Budgets*.
2. Sign in with `aws configure`, using an IAM user and not the root account.
3. Open a **new** terminal, so no test settings are left in it, and check the account:

   ```powershell
   aws sts get-caller-identity
   ```

## 1. Create the resources

Nothing runs yet after this step: both services start with 0 containers.

```powershell
$myIp = (Invoke-RestMethod https://checkip.amazonaws.com).Trim()
aws cloudformation deploy --region eu-central-1 --stack-name cloud-video-converter `
  --template-file infra/template.yml --capabilities CAPABILITY_IAM `
  --parameter-overrides "MyIp=$myIp/32"
aws cloudformation describe-stacks --region eu-central-1 --stack-name cloud-video-converter `
  --query "Stacks[0].Outputs" --output table
```

`MyIp` is the only address that can open the API. After a change of network, run the
same commands again.

In a new AWS account, the first attempt can fail with *"Unable to assume the service
linked role"*. Delete the stack (step 5) and try again.

## 2. Build and upload the Docker images

```powershell
$account = aws sts get-caller-identity --query Account --output text
$registry = "$account.dkr.ecr.eu-central-1.amazonaws.com"
aws ecr get-login-password --region eu-central-1 | docker login --username AWS --password-stdin $registry
foreach ($name in "api", "worker") {
  docker build --platform linux/amd64 -t "$registry/cloud-video-converter/${name}:latest" ./$name
  docker push "$registry/cloud-video-converter/${name}:latest"
}
```

If a container is already running when you push a new image, replace it:

```powershell
aws ecs update-service --region eu-central-1 --cluster cloud-video-converter --service worker --force-new-deployment
```

## 3. Demo: turn the system on and off

```powershell
aws ecs update-service --region eu-central-1 --cluster cloud-video-converter --service api --desired-count 1
aws ecs update-service --region eu-central-1 --cluster cloud-video-converter --service worker --desired-count 1
```

Public address of the API: AWS console → *ECS* → cluster → service `api` → *Tasks* →
the task → *Public IP*. Then open `http://PUBLIC_IP:8000/docs`.

**Set both back to `--desired-count 0` afterwards.** Running containers cost money.

## 4. Benchmark: 1, 2, 4, 6 and 8 workers

Every worker uses 1 vCPU. Only the workers run on Fargate, and the laptop sends the jobs.
The script refuses to start if the API is on, or if the workers would need more vCPUs than
the account may use (`FARGATE_VCPU_QUOTA` in `experiments/scalers.py`, now 30).

1. In `.env`, delete `AWS_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`,
   and set `BUCKET_NAME` to the `BucketName` output of step 1.
2. Test first with one worker and three clips. Delete the results folder `fargate-test`
   afterwards:

   ```powershell
   New-Item -ItemType Directory -Force samples/test-clips | Out-Null
   Copy-Item samples/clips/clip_0[1-3].mp4 samples/test-clips
   python experiments/run_benchmark.py --name fargate-test --target ecs --cluster cloud-video-converter --service worker --workers 1 --resolutions 480 --clips-dir samples/test-clips
   ```

3. Measure, with the same batch as on the laptop. Keep the laptop awake and online:

   ```powershell
   python experiments/run_benchmark.py --name fargate --label "AWS Fargate, 1 vCPU each" --target ecs --cluster cloud-video-converter --service worker --workers 1 2 4 6 8 --resolutions 480
   ```

   Run the same command again with `--append` for a second round. `summary.csv` then
   contains the averages.

4. Compare with the laptop. `--split-rounds` draws every round as its own line, because AWS
   can give the workers different processors (see *Sonuçlar* in the main README):

   ```powershell
   python experiments/analyze.py experiments/results/local-1cpu experiments/results/fargate --split-rounds --output experiments/results/laptop-vs-fargate.png
   ```

If a run stops halfway, the finished worker counts are kept. Wait until the queue is
empty (or purge it), then add only the missing ones, for example `--workers 6 8 --append`.

To return to the local environment: `Copy-Item .env.example .env -Force`.

## 5. Delete everything

The bucket must be empty first, or the deletion fails. Download what you want to keep.

```powershell
$account = aws sts get-caller-identity --query Account --output text
aws s3 rm "s3://cloud-video-converter-$account" --recursive
aws cloudformation delete-stack --region eu-central-1 --stack-name cloud-video-converter
aws cloudformation wait stack-delete-complete --region eu-central-1 --stack-name cloud-video-converter
```

The last command prints nothing when the deletion worked.

## What was tested without AWS

The template passes `cfn-lint`. With the local emulator, the stack was created, updated
and deleted, except for the image repositories, whose deletion the emulator could not
test. The image upload, the permissions and real containers on Fargate were tested on real
AWS on 14 December 2026. Only step 5 (delete everything) has not run on real AWS yet.
