"""Generate synthetic CFR videos and time the current conversion pipeline.

Run from the repository root with: python benchmarks/benchmark.py --output-dir /tmp/asciivids-benchmark
The output directory contains generated media and results.json; keep it outside Git.
"""

import argparse
import json
import platform
import subprocess
import sys
import time
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

import cv2
import ffmpeg_binaries

try:
    import resource
except ImportError:  # Windows has no resource module.
    resource = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402


SIZES = {"720p": (1280, 720), "1080p": (1920, 1080)}
RATES = (24, 30)
WIDTHS = (80, 120, 160)


def probe(path):
    result = subprocess.run(
        [
            str(ffmpeg_binaries.FFPROBE_PATH), "-v", "error", "-count_frames",
            "-show_entries", "format=duration:stream=codec_type,nb_read_frames",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    data = json.loads(result.stdout)
    video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
    audio_present = any(stream["codec_type"] == "audio" for stream in data["streams"])
    return float(data["format"]["duration"]), int(video["nb_read_frames"]), audio_present


def generate_source(path, size, fps, duration):
    width, height = size
    subprocess.run(
        [
            str(ffmpeg_binaries.FFMPEG_PATH), "-hide_banner", "-loglevel", "error", "-n",
            "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}",
            "-c:v", "mpeg4", "-q:v", "5", "-c:a", "aac", "-b:a", "128k",
            "-shortest", str(path),
        ],
        capture_output=True, text=True, check=True,
    )


def measure(input_path, output_path, columns, color=False):
    elapsed = {name: 0.0 for name in ("preflight", "decode", "ascii", "render", "encode", "mux")}
    original_capture = cv2.VideoCapture
    original_writer = cv2.VideoWriter
    original_ascii = main.frame_to_ascii
    original_render = main.render_ascii
    original_preflight = main.check_constant_frame_rate
    original_mux = main.mux_audio

    def timed(name, function):
        def wrapper(*args, **kwargs):
            start = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                elapsed[name] += time.perf_counter() - start
        return wrapper

    class Capture:
        def __init__(self, *args, **kwargs):
            self.inner = original_capture(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def read(self):
            return timed("decode", self.inner.read)()

    class Writer:
        def __init__(self, *args, **kwargs):
            self.inner = original_writer(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def write(self, frame):
            return timed("encode", self.inner.write)(frame)

        def release(self):
            return timed("encode", self.inner.release)()

    with (
        patch.object(cv2, "VideoCapture", Capture),
        patch.object(cv2, "VideoWriter", Writer),
        patch.object(main, "frame_to_ascii", timed("ascii", original_ascii)),
        patch.object(main, "render_ascii", timed("render", original_render)),
        patch.object(main, "check_constant_frame_rate", timed("preflight", original_preflight)),
        patch.object(main, "mux_audio", timed("mux", original_mux)),
    ):
        start = time.perf_counter()
        main.convert_video(input_path, output_path, columns, color=color)
        total = time.perf_counter() - start

    input_duration, input_frames, input_audio = probe(input_path)
    output_duration, output_frames, output_audio = probe(output_path)
    if (input_frames != output_frames or input_audio != output_audio
            or abs(input_duration - output_duration) > 1 / 24):
        raise RuntimeError(f"Output timing mismatch: {input_path} -> {output_path}")
    subprocess.run(
        [str(ffmpeg_binaries.FFMPEG_PATH), "-v", "error", "-i", str(output_path), "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    peak_mb = None
    if resource is not None:
        peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_mb = peak_rss / (1024 * 1024) if sys.platform == "darwin" else peak_rss / 1024
    return {
        "input_bytes": input_path.stat().st_size,
        "output_bytes": output_path.stat().st_size,
        "input_duration_s": input_duration,
        "output_duration_s": output_duration,
        "input_frames": input_frames,
        "output_frames": output_frames,
        "total_s": total,
        "processed_fps": output_frames / total,
        "peak_rss_mb": peak_mb,
        "stage_s": {**elapsed, "other": max(0.0, total - sum(elapsed.values()))},
    }


def main_cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="directory for generated media and results")
    parser.add_argument("--duration", type=float, default=2.0, help="source seconds (default: 2)")
    parser.add_argument("--color", action="store_true", help="benchmark source-colored output")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--input", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--width", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(measure(args.input, args.output, args.width, args.color)))
        return
    if args.duration <= 0:
        parser.error("--duration must be positive")
    directory = args.output_dir or Path(mkdtemp(prefix="asciivids-benchmark-"))
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        parser.error("--output-dir must be empty to avoid overwriting benchmark files")
    directory.mkdir(parents=True, exist_ok=True)
    results = []
    for label, size in SIZES.items():
        for fps in RATES:
            source = directory / f"input_{label}_{fps}fps.mp4"
            generate_source(source, size, fps, args.duration)
            for columns in WIDTHS:
                output = directory / f"output_{label}_{fps}fps_{columns}cols.mp4"
                completed = subprocess.run(
                    [
                        sys.executable, str(Path(__file__).resolve()), "--worker",
                        "--input", str(source), "--output", str(output), "--width", str(columns),
                        *(["--color"] if args.color else []),
                    ],
                    capture_output=True, text=True, check=True,
                )
                result = json.loads(completed.stdout.splitlines()[-1])
                result.update(resolution=label, source_fps=fps, columns=columns)
                results.append(result)
                print(
                    f"{label} {fps} fps, {columns} cols: "
                    f"{result['total_s']:.2f}s, {result['processed_fps']:.1f} processed fps",
                    flush=True,
                )
    report = {
        "environment": {"platform": platform.platform(), "python": platform.python_version(), "opencv": cv2.__version__},
        "duration_requested_s": args.duration,
        "color": args.color,
        "cases": results,
    }
    (directory / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"Results: {directory / 'results.json'}")


if __name__ == "__main__":
    main_cli()
