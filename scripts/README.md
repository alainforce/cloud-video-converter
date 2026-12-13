# scripts/

Helper scripts used during development.

- `make_test_video.py`: generates a synthetic 1080p test video into `samples/`.
- `convert_local.py`: converts a local video to several resolutions with
  FFmpeg (no cloud). Its logic becomes the core of the worker.
- `make_benchmark_clips.py`: downloads the film *Big Buck Bunny* (CC BY, Blender
  Foundation) and cuts it into 20 clips in `samples/clips/`.
- `setup_local_aws.py`: creates the S3 bucket and the SQS queues in the local
  AWS emulator (Floci). Safe to run twice. It refuses to touch real AWS unless
  `--real-aws` is given and confirmed. The real deployment uses
  `infra/template.yml` instead, which creates the same bucket and queues.
