"""
Convert videos with FFmpeg. Used by the cloud worker and by scripts/convert_local.py.

This file knows nothing about AWS: it only turns one local file into another.
"""

import subprocess
import time
from pathlib import Path


def build_output_path(input_path: Path, height: int, output_dir: Path) -> Path:
    """Return the output file path, e.g. output/holiday_480p.mp4."""
    return output_dir / f"{input_path.stem}_{height}p.mp4"


def build_ffmpeg_command(input_path: Path, output_path: Path, height: int) -> list[str]:
    """Return the FFmpeg command (as a list of arguments) for one conversion."""
    return [
        "ffmpeg",
        "-y",                         # overwrite the output file if it already exists
        "-nostdin",                   # never wait for keyboard input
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
