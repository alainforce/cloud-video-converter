"""
Download the film "Big Buck Bunny" and cut it into clips for the benchmark.

A real film is a better test than a synthetic pattern: it has motion, details
and scene changes, so FFmpeg has to work as hard as with a user's video.

Film: Big Buck Bunny, (c) copyright 2008, Blender Foundation, www.bigbuckbunny.org
License: Creative Commons Attribution 3.0

Usage:
    python scripts/make_benchmark_clips.py                 # 20 clips of about 30 s
    python scripts/make_benchmark_clips.py --seconds 60 --count 10
"""

import argparse
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = PROJECT_ROOT / "samples"
CLIPS_DIR = SAMPLES_DIR / "clips"

FILM_NAME = "bbb_sunflower_1080p_30fps_normal.mp4"
FILM_URL = f"https://download.blender.org/demo/movies/BBB/{FILM_NAME}.zip"


def download_film(film_path: Path) -> None:
    """Download and unzip the film (about 263 MB). Does nothing if we already have it."""
    if film_path.exists():
        print(f"Film already here: {film_path.name}")
        return

    print(f"Downloading {FILM_URL} (about 263 MB, be patient)...")
    zip_path = film_path.with_suffix(".zip")
    # Download under a temporary name, so an interrupted download is never used
    partial_path = film_path.with_suffix(".part")
    with urllib.request.urlopen(FILM_URL, timeout=60) as response, partial_path.open("wb") as file:
        shutil.copyfileobj(response, file)
    partial_path.replace(zip_path)

    with zipfile.ZipFile(zip_path) as archive:
        with archive.open(FILM_NAME) as source, partial_path.open("wb") as target:
            shutil.copyfileobj(source, target)
    partial_path.replace(film_path)
    zip_path.unlink()


def cut_film(film_path: Path, seconds: int, count: int) -> list[Path]:
    """Cut the beginning of the film into clips, and return their paths."""
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    for old_clip in CLIPS_DIR.glob("clip_*.mp4"):
        old_clip.unlink()

    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-t", str(seconds * count),         # only read the part we need
        "-i", str(film_path),
        "-map", "0:v:0", "-map", "0:a:0",   # the first video and the first audio track
        "-c", "copy",                       # cut without converting: fast, no quality loss
        "-f", "segment",
        "-segment_time", str(seconds),
        "-segment_start_number", "1",
        "-reset_timestamps", "1",           # every clip starts at 0:00
        str(CLIPS_DIR / "clip_%02d.mp4"),
    ]
    subprocess.run(command, check=True)

    clips = sorted(CLIPS_DIR.glob("clip_*.mp4"))
    # FFmpeg can only cut at certain frames, which can leave a tiny extra clip at the end
    for extra_clip in clips[count:]:
        extra_clip.unlink()
    return clips[:count]


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the video clips for the benchmark.")
    parser.add_argument("--seconds", type=int, default=30, help="length of each clip (default: 30)")
    parser.add_argument("--count", type=int, default=20, help="number of clips (default: 20)")
    args = parser.parse_args()

    if shutil.which("ffmpeg") is None:
        print("Error: ffmpeg was not found. Install it and make sure it is on your PATH.")
        return 1

    SAMPLES_DIR.mkdir(exist_ok=True)
    film_path = SAMPLES_DIR / FILM_NAME
    download_film(film_path)
    clips = cut_film(film_path, args.seconds, args.count)

    total_mb = sum(clip.stat().st_size for clip in clips) / (1024 * 1024)
    print(f"Created {len(clips)} clips in {CLIPS_DIR} ({total_mb:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
