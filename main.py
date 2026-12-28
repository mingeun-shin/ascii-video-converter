"""Convert an MP4 or MOV into an ASCII MP4."""

import argparse
import json
import math
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import cv2
import ffmpeg_binaries
import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont


ASCII_CHARS = " .:-=+*#%@"
FONT_SIZE = 14
# Variable-rate input is written at the first of these that keeps up with its frames.
VFR_OUTPUT_RATES = (24, 25, 30, 50, 60)
# name: (foreground, background, invert). Dark ink on light paper needs the order flipped.
PALETTES = {
    "classic": ("white", "black", False),
    "green": ("#33ff66", "#001100", False),
    "amber": ("#ffb000", "#140c00", False),
    "paper": ("#222222", "#f4ecd8", True),
}
FONT_CANDIDATES = (
    "/System/Library/Fonts/Menlo.ttc",  # macOS
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",  # Linux
    "C:/Windows/Fonts/consola.ttf",  # Windows
)


def load_font(font_path=None, size=FONT_SIZE):
    candidates = (font_path,) if font_path else FONT_CANDIDATES
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            try:
                return ImageFont.truetype(str(candidate), size)
            except OSError:
                pass
    if font_path:
        raise ValueError(f"Cannot load font: {font_path}")
    raise RuntimeError("No monospace font found; pass --font /path/to/font.ttf")


def calculate_grid_size(source_width, source_height, columns, cell_width, cell_height):
    rows = max(1, round(columns * source_height / source_width * cell_width / cell_height))
    return columns, rows


def sample_cells(image, columns, rows):
    """Average an image down (or interpolate it up) to one pixel per character cell."""
    height, width = image.shape[:2]
    interpolation = cv2.INTER_AREA if columns < width or rows < height else cv2.INTER_LINEAR
    return cv2.resize(image, (columns, rows), interpolation=interpolation)


def frame_to_ascii(frame, columns, rows, chars=ASCII_CHARS, invert=False, contrast=1.0):
    samples = sample_cells(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), columns, rows)
    if contrast != 1:
        samples = np.clip((samples - 127.5) * contrast + 127.5, 0, 255).round()
    # Use a wide integer so long custom character ramps do not overflow.
    indices = samples.astype(np.uint64) * (len(chars) - 1) // 255
    if invert:
        indices = len(chars) - 1 - indices
    characters = np.frombuffer(chars.encode("ascii"), np.uint8)
    return [row.tobytes().decode("ascii") for row in characters[indices]]


def build_atlas(font, cell_width, cell_height):
    """Draw each printable ASCII character once, as a grayscale mask."""
    tiles = []
    for code in range(32, 127):
        tile = Image.new("L", (cell_width, cell_height))
        # "la" keeps one baseline; "lt" would move each glyph up to the top of the cell.
        # shortcut: ink past the cell edge (about 1px) is clipped; overlap tiles if a font needs it.
        ImageDraw.Draw(tile).text((0, 0), chr(code), font=font, fill=255, anchor="la")
        tiles.append(np.asarray(tile))
    return np.stack(tiles)


def render_ascii(lines, atlas, foreground=(255, 255, 255), background=(0, 0, 0), cell_colors=None):
    """Tile cached glyphs into a BGR frame. Colors are given as RGB.

    cell_colors, a rows x columns BGR image, colors each glyph and replaces foreground.
    """
    codes = np.frombuffer("".join(lines).encode("ascii"), np.uint8).reshape(len(lines), -1)
    rows, columns = codes.shape
    cell_height, cell_width = atlas.shape[1:]
    mask = atlas[codes - 32].swapaxes(1, 2).reshape(rows * cell_height, columns * cell_width)
    # The MP4 encoder expects even dimensions. Padding uses the background color.
    mask = np.pad(mask, ((0, mask.shape[0] % 2), (0, mask.shape[1] % 2)))
    if cell_colors is not None:
        ink = cell_colors.repeat(cell_height, axis=0).repeat(cell_width, axis=1)
        ink = np.pad(ink, ((0, mask.shape[0] - ink.shape[0]), (0, mask.shape[1] - ink.shape[1]), (0, 0)))
        coverage = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
        paper = np.full_like(ink, background[::-1])
        return cv2.add(
            cv2.multiply(ink, coverage, scale=1 / 255),
            cv2.multiply(paper, 255 - coverage, scale=1 / 255),
        )
    # One lookup table maps glyph coverage (0..255) to the blended color.
    alpha = np.arange(256, dtype=np.uint32)[:, None]
    ink = np.array(foreground[::-1], np.uint32)
    paper = np.array(background[::-1], np.uint32)
    table = ((ink * alpha + paper * (255 - alpha) + 127) // 255).astype(np.uint8)
    return cv2.LUT(cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR), table[None])


def progress_line(done, total, elapsed):
    speed = done / elapsed if elapsed > 0 else 0
    if total is None:
        return f"Frames: {done}  {speed:.0f} fps"
    # The container's frame count can be slightly off, so never show more than 100%.
    total = max(total, done)
    remaining = round((total - done) / speed) if speed else 0
    return (
        f"Frames: {done}/{total} ({100 * done // total}%)  {speed:.0f} fps  "
        f"{remaining // 60}:{remaining % 60:02d} left"
    )


class FrameWriter:
    """Encode BGR frames to a silent H.264 MP4 by piping them into FFmpeg."""

    def __init__(self, path, fps, size):
        # A file, not a pipe: an unread error pipe could fill up and stall FFmpeg.
        self.log = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            [
                str(ffmpeg_binaries.FFMPEG_PATH), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}",
                "-framerate", str(fps), "-i", "pipe:0",
                # yuv420p is the H.264 pixel format that browsers and phones can play.
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                # Tells players which color conversion was used, so HD players do not guess.
                "-colorspace", "smpte170m",
                str(path),
            ],
            stdin=subprocess.PIPE, stderr=self.log,
        )

    def write(self, frame):
        try:
            self.process.stdin.write(frame.tobytes())
        except OSError:
            self.close()
            raise RuntimeError("FFmpeg stopped accepting frames") from None

    def close(self):
        """Finish the file, raising if FFmpeg reported a failure."""
        try:
            self.process.stdin.close()
        except OSError:
            pass  # FFmpeg already exited; its exit code and log say why.
        code = self.process.wait()
        self.log.seek(0)
        error = self.log.read().decode(errors="replace").strip()[-1000:]
        self.log.close()
        if code != 0:
            raise RuntimeError(f"FFmpeg could not encode the video: {error}")

    def abort(self):
        """Stop FFmpeg without finishing the file. Safe to call after close()."""
        if self.process.poll() is None:
            self.process.kill()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.process.wait()
        self.log.close()


def mux_audio(silent_path, source_path, output_path, video_delay=0):
    """Combine rendered video with the source's first audio track, if present."""
    common = [
        str(ffmpeg_binaries.FFMPEG_PATH),
        "-hide_banner", "-loglevel", "error", "-y",
        # Keeps the gap when the source's picture starts after its audio.
        "-itsoffset", f"{video_delay:.6f}",
        "-i", str(silent_path),
        "-i", str(source_path),
        "-map", "0:v:0",
        "-map", "1:a:0?",
        "-c:v", "copy",
        "-movflags", "+faststart",
    ]
    # Copying keeps AAC audio intact. If MP4 cannot hold the source codec,
    # transcode that audio track to AAC instead.
    for audio_options in (["-c:a", "copy"], ["-c:a", "aac", "-b:a", "192k"]):
        result = subprocess.run(
            [*common, *audio_options, str(output_path)],
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            return
    raise RuntimeError(f"FFmpeg could not add audio: {result.stderr.strip()[-1000:]}")


def read_frame_times(input_path):
    """Return frame start times from the first frame, the last one's end, and the video's delay.

    The delay is how long after the start of the file (usually the audio) the picture begins.
    """
    result = subprocess.run(
        [
            str(ffmpeg_binaries.FFPROBE_PATH), "-v", "error", "-select_streams", "v:0",
            "-show_entries",
            "frame=best_effort_timestamp_time,duration_time,pkt_duration_time:format=start_time",
            "-of", "json", str(input_path),
        ],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"FFprobe could not inspect frame timing: {result.stderr.strip()[-1000:]}")
    data = json.loads(result.stdout)
    frames = data.get("frames", [])
    if not frames:
        raise RuntimeError("No frames could be decoded from the input video")
    try:
        times = np.array([float(frame["best_effort_timestamp_time"]) for frame in frames])
    except (KeyError, ValueError) as exc:
        raise RuntimeError("FFprobe returned an invalid frame timestamp") from exc
    delay = max(0.0, float(times[0]) - float(data.get("format", {}).get("start_time", times[0])))
    times -= times[0]
    # Older and newer FFprobe builds name the duration differently.
    last = frames[-1].get("duration_time") or frames[-1].get("pkt_duration_time")
    if last is None:
        last = np.median(np.diff(times)) if len(times) > 1 else 0
    return times, float(times[-1]) + float(last), delay


def plan_timing(times, end, fps):
    """Return the output frame rate and how many times to write each source frame.

    Repeats is None for constant-rate input, which is copied frame for frame. Otherwise each
    frame stays on screen for its original time, rounded to the nearest output frame.
    """
    # Compare against the start, not the previous frame, so small errors cannot add up.
    drift = np.abs(times - np.arange(len(times)) / fps)
    if drift.max() <= max(0.002, 0.5 / fps):
        return fps, None
    gaps = np.diff(times)
    if (gaps < 0).any() or not (gaps > 0).any():
        raise ValueError("Input frame timestamps are not in order")
    # The 5th percentile ignores the odd pair of frames that arrive unusually close together.
    needed = 1 / np.percentile(gaps[gaps > 0], 5)
    output_fps = next((r for r in VFR_OUTPUT_RATES if r >= 0.95 * needed), VFR_OUTPUT_RATES[-1])
    starts = np.round(np.append(times, end) * output_fps).astype(int)
    return output_fps, np.diff(starts)


def convert_video(
    input_path, output_path, columns, font_path=None,
    chars=ASCII_CHARS, invert=False, foreground="white", background="black", color=False,
    font_size=FONT_SIZE, contrast=1.0,
):
    input_path = Path(input_path).expanduser()
    output_path = Path(output_path).expanduser()
    if not input_path.is_file():
        raise ValueError(f"Input file does not exist: {input_path}")
    if input_path.suffix.lower() not in {".mp4", ".mov"}:
        raise ValueError("Input must be an MP4 or MOV file")
    if output_path.suffix.lower() != ".mp4":
        raise ValueError("Output filename must end in .mp4")
    if input_path.resolve() == output_path.resolve():
        raise ValueError("Input and output paths must be different")
    if output_path.exists():
        raise ValueError(f"Output already exists: {output_path}")
    if columns < 1:
        raise ValueError("--width must be a positive integer")
    if len(chars) < 2 or any(not 32 <= ord(char) <= 126 for char in chars):
        raise ValueError("--chars must contain at least two printable ASCII characters")
    if not 6 <= font_size <= 72:
        raise ValueError("--font-size must be between 6 and 72")
    if not (math.isfinite(contrast) and contrast > 0):
        raise ValueError("--contrast must be a positive number")
    colors = {}
    for option, value in (("--foreground", foreground), ("--background", background)):
        try:
            rgb = ImageColor.getrgb(value)
        except ValueError as exc:
            raise ValueError(f"{option} must be an RGB color name or hex value") from exc
        if len(rgb) != 3:
            raise ValueError(f"{option} must be an RGB color name or hex value")
        colors[option] = rgb

    started = time.monotonic()
    font = load_font(font_path, font_size)
    cell_width = math.ceil(font.getlength("M"))
    ascent, descent = font.getmetrics()
    cell_height = ascent + descent
    if cell_width < 1 or cell_height < 1:
        raise RuntimeError("The chosen font has invalid character dimensions")

    capture = cv2.VideoCapture(str(input_path))
    if not capture.isOpened():
        capture.release()
        raise RuntimeError(
            "Cannot open input video; it may be corrupt, contain no video, "
            "or use an unsupported codec"
        )

    writer = None
    temp_path = None
    muxed_path = None
    processed = written = 0
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        source_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        source_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        reported_count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        total = round(reported_count) if math.isfinite(reported_count) and reported_count > 0 else None
        if not math.isfinite(fps) or fps <= 0:
            raise RuntimeError("Input video does not report a valid frame rate")
        if source_width < 1 or source_height < 1:
            raise RuntimeError("Input video does not report valid frame dimensions")
        print("Checking frame timing...")
        times, end, delay = read_frame_times(input_path)
        output_fps, repeats = plan_timing(times, end, fps)
        if repeats is not None:
            total = len(times)
            print(f"Variable frame rate: writing at {output_fps} fps and keeping each frame's timing")

        _, rows = calculate_grid_size(source_width, source_height, columns, cell_width, cell_height)
        output_width = columns * cell_width
        output_height = rows * cell_height
        output_size = (output_width + output_width % 2, output_height + output_height % 2)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = output_path.with_name(f".{output_path.stem}.{uuid.uuid4().hex}.mp4")
        writer = FrameWriter(temp_path, output_fps, output_size)

        print(f"Converting at {output_fps:.3f} fps, {columns} columns x {rows} rows")
        loop_started = reported = time.monotonic()
        atlas = build_atlas(font, cell_width, cell_height)
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            copies = 1
            if repeats is not None and processed < len(repeats):
                copies = int(repeats[processed])
            if copies:
                lines = frame_to_ascii(frame, columns, rows, chars, invert, contrast)
                output_frame = render_ascii(
                    lines, atlas, colors["--foreground"], colors["--background"],
                    sample_cells(frame, columns, rows) if color else None,
                )
                for _ in range(copies):
                    writer.write(output_frame)
                written += copies
            processed += 1
            now = time.monotonic()
            if now - reported >= 0.25:
                reported = now
                # Padding erases the end of a longer previous line.
                print(f"\r{progress_line(processed, total, now - loop_started):<60}", end="", flush=True)

        if processed == 0:
            raise RuntimeError("No frames could be decoded from the input video")
        if total is not None and processed < total - 1:
            raise RuntimeError(f"Video ended early: decoded {processed} of about {total} frames")
        if repeats is not None and processed > len(times) + 1:
            raise RuntimeError("Decoded frames do not match the input's timestamps")
        print(f"\r{progress_line(processed, processed, time.monotonic() - loop_started):<60}")
        writer.close()
        writer = None
        print("Adding audio...")
        if not temp_path.is_file() or temp_path.stat().st_size == 0:
            raise RuntimeError("The encoder did not produce a video file")
        muxed_path = output_path.with_name(f".{output_path.stem}.{uuid.uuid4().hex}.muxed.mp4")
        mux_audio(temp_path, input_path, muxed_path, delay)
        if not muxed_path.is_file() or muxed_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not produce a video file")
        if output_path.exists():
            raise ValueError(f"Output appeared during conversion: {output_path}")
        muxed_path.rename(output_path)
        muxed_path = None
        elapsed = time.monotonic() - started
        print(
            f"Done: {processed} frames in {elapsed:.1f}s "
            f"({written / output_fps / elapsed:.1f}x real time)\n"
            f"Output: {output_path} ({output_size[0]}x{output_size[1]}, "
            f"{output_path.stat().st_size / 1_000_000:.1f} MB)"
        )
    finally:
        capture.release()
        if writer is not None:
            writer.abort()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        if muxed_path is not None:
            muxed_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="MP4 or MOV file")
    parser.add_argument("--output", type=Path, help="destination MP4 (default: INPUT_ascii.mp4)")
    parser.add_argument("--width", type=int, default=120, help="characters per row (default: 120)")
    parser.add_argument("--font", type=Path, help="path to a monospace .ttf or .ttc font")
    parser.add_argument("--chars", default=ASCII_CHARS, help="brightness characters, darkest to brightest")
    parser.add_argument("--invert", action="store_true", help="map bright areas to sparse characters")
    parser.add_argument("--font-size", type=int, default=FONT_SIZE, help="glyph size; larger gives a higher-resolution output (default: 14)")
    parser.add_argument("--contrast", type=float, default=1.0, help="above 1 spreads dark and bright apart (default: 1.0)")
    parser.add_argument("--palette", choices=PALETTES, default="classic", help="preset text and background colors")
    text_color = parser.add_mutually_exclusive_group()
    text_color.add_argument("--foreground", help="ASCII text color (name or hex); overrides --palette")
    text_color.add_argument("--color", action="store_true", help="color each character from the source video")
    parser.add_argument("--background", help="background color (name or hex); overrides --palette")
    args = parser.parse_args()
    output = args.output or args.input.with_name(f"{args.input.stem}_ascii.mp4")
    foreground, background, flipped = PALETTES[args.palette]
    try:
        convert_video(
            args.input, output, args.width, args.font,
            chars=args.chars, invert=args.invert != flipped,
            foreground=args.foreground or foreground, background=args.background or background,
            color=args.color, font_size=args.font_size, contrast=args.contrast,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
