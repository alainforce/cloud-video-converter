"""
Convert a local video to several resolutions with FFmpeg (no cloud involved).

For each requested height (480, 720, ...) this script runs FFmpeg once and
saves the result as  output/<name>_<height>p.mp4.  The conversion itself is in
worker/converter.py, so this script and the cloud worker run the same code.

Usage:
    python scripts/convert_local.py samples/test_1080p.mp4
    python scripts/convert_local.py samples/test_1080p.mp4 --resolutions 360 480 720
"""

import argparse
import shutil
import sys
from pathlib import Path

# Project root = the folder one level above scripts/
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Let Python find converter.py, which lives in the worker/ folder
sys.path.insert(0, str(PROJECT_ROOT / "worker"))
from converter import convert_video  # noqa: E402

DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
DEFAULT_RESOLUTIONS = [480, 720]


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
