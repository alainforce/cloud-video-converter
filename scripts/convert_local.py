"""
Convert a local video to several resolutions with FFmpeg (no cloud involved).

For each requested height (480, 720, ...) this script runs FFmpeg once and
saves the result as  output/<name>_<height>p.mp4.  The functions here will
become the core of the cloud worker later.

Usage:
    python scripts/convert_local.py samples/test_1080p.mp4
    python scripts/convert_local.py samples/test_1080p.mp4 --resolutions 360 480 720
"""

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

# Project root = the folder one level above scripts/
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
DEFAULT_RESOLUTIONS = [480, 720]


def build_output_path(input_path: Path, height: int, output_dir: Path) -> Path:
    """Return the output file path, e.g. output/holiday_480p.mp4."""
    return output_dir / f"{input_path.stem}_{height}p.mp4"


def build_ffmpeg_command(input_path: Path, output_path: Path, height: int) -> list[str]:
    """Return the FFmpeg command (as a list of arguments) for one conversion."""
    return [
        "ffmpeg",
        "-y",                         # overwrite the output file if it already exists
        "-hide_banner",               # don't print FFmpeg's long version banner
        "-loglevel", "error",         # only print real errors
        "-i", str(input_path),        # the input video
        # Resize: set the height, and let FFmpeg compute the width (-2) so the
        # aspect ratio is kept and the width is an even number (H.264 needs that)
        "-vf", f"scale=-2:{height}",
        "-c:v", "libx264",            # video codec: H.264
        "-pix_fmt", "yuv420p",        # pixel format every player understands
        "-c:a", "aac",                # audio codec: AAC
        str(output_path),
    ]


def convert_video(input_path: Path, height: int, output_dir: Path) -> tuple[Path, float]:
    """
    Convert one video to one resolution.

    Returns the output path and how many seconds the conversion took.
    Raises RuntimeError if FFmpeg fails.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = build_output_path(input_path, height, output_dir)
    command = build_ffmpeg_command(input_path, output_path, height)

    start = time.perf_counter()
    result = subprocess.run(command, capture_output=True, text=True)
    elapsed = time.perf_counter() - start

    # FFmpeg returns 0 on success; anything else means it failed
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg failed for {height}p:\n{result.stderr}")

    return output_path, elapsed


def file_size_mb(path: Path) -> float:
    """Return the size of a file in megabytes."""
    return path.stat().st_size / (1024 * 1024)


def parse_arguments() -> argparse.Namespace:
    """Read the options typed on the command line."""
    parser = argparse.ArgumentParser(description="Convert a local video to several resolutions.")
    parser.add_argument("input", type=Path, help="path of the video to convert")
    parser.add_argument(
        "--resolutions", type=int, nargs="+", default=DEFAULT_RESOLUTIONS,
        help="target heights in pixels (default: 480 720)",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="where to save the results")
    return parser.parse_args()


def main() -> int:
    args = parse_arguments()

    # Check everything we need before starting the slow work
    if shutil.which("ffmpeg") is None:
        print("Error: ffmpeg was not found. Install it and make sure it is on your PATH.")
        return 1
    if not args.input.is_file():
        print(f"Error: input video not found: {args.input}")
        return 1

    print(f"Input: {args.input.name} ({file_size_mb(args.input):.2f} MB)")

    total_seconds = 0.0
    for height in args.resolutions:
        try:
            output_path, elapsed = convert_video(args.input, height, args.output_dir)
        except RuntimeError as error:
            print(error)
            return 1
        total_seconds += elapsed
        print(f"  {height}p -> {output_path.name}: {file_size_mb(output_path):.2f} MB in {elapsed:.2f} s")

    print(f"Total conversion time: {total_seconds:.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
