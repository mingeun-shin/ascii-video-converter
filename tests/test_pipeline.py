"""End-to-end checks using a small video with matching visual and audio markers."""

import json
import math
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import cv2
import ffmpeg_binaries
import numpy as np

import main


FPS = 30
DURATION = 2
SAMPLE_RATE = 48_000
MARKERS = (0.5, 1.5)


def run_ffmpeg(*args):
    return subprocess.run(
        [str(ffmpeg_binaries.FFMPEG_PATH), "-hide_banner", "-loglevel", "error", *map(str, args)],
        capture_output=True,
        text=True,
        check=True,
    )


def probe(path):
    result = subprocess.run(
        [
            str(ffmpeg_binaries.FFPROBE_PATH), "-v", "error", "-count_frames",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,avg_frame_rate,start_time,duration,nb_read_frames",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


def flash_onsets(path):
    capture = cv2.VideoCapture(str(path))
    active = []
    frame_number = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame.mean() > 2:
                active.append(frame_number)
            frame_number += 1
    finally:
        capture.release()
    onsets = [n / FPS for n in active if n - 1 not in active]
    return frame_number, onsets


def decoded_audio(path):
    result = subprocess.run(
        [
            str(ffmpeg_binaries.FFMPEG_PATH), "-v", "error", "-i", str(path),
            "-map", "0:a:0", "-f", "s16le", "-acodec", "pcm_s16le",
            "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1",
        ],
        capture_output=True, check=True,
    )
    return np.frombuffer(result.stdout, dtype="<i2")


def tone_onsets(samples):
    hop = SAMPLE_RATE // 100
    active = []
    for index in range(0, len(samples) - hop + 1, hop):
        window = samples[index:index + hop].astype(np.float64)
        if np.sqrt(np.mean(window * window)) > 1000:
            active.append(index // hop)
    return [n / 100 for n in active if n - 1 not in active]


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="ascii-video-converter-tests-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.directory = Path(cls.temporary.name)
        silent = cls.silent = cls.directory / "silent.mp4"
        audio = cls.directory / "markers.wav"
        cls.source = cls.directory / "source.mp4"

        writer = cv2.VideoWriter(
            str(silent), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (160, 90)
        )
        if not writer.isOpened():
            raise RuntimeError("OpenCV MP4 writer unavailable")
        try:
            for frame_number in range(FPS * DURATION):
                frame = np.zeros((90, 160, 3), dtype=np.uint8)
                if any(start <= frame_number / FPS < start + 0.2 for start in MARKERS):
                    frame[:] = 255
                writer.write(frame)
        finally:
            writer.release()

        times = np.arange(SAMPLE_RATE * DURATION) / SAMPLE_RATE
        gate = np.zeros(times.shape, dtype=bool)
        for start in MARKERS:
            gate |= (times >= start) & (times < start + 0.2)
        samples = (gate * np.sin(2 * np.pi * 1000 * times) * 16000).astype("<i2")
        with wave.open(str(audio), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(samples.tobytes())

        run_ffmpeg(
            "-y", "-i", silent, "-i", audio, "-c:v", "copy",
            "-c:a", "aac", "-b:a", "128k", "-shortest", cls.source,
        )

    def test_conversion_preserves_video_and_audio_timing(self):
        output = self.directory / "converted.mp4"
        main.convert_video(self.source, output, 40)

        source_info = probe(self.source)
        output_info = probe(output)
        source_streams = {s["codec_type"]: s for s in source_info["streams"]}
        output_streams = {s["codec_type"]: s for s in output_info["streams"]}
        self.assertEqual(set(output_streams), {"video", "audio"})
        self.assertEqual(output_streams["video"]["nb_read_frames"], str(FPS * DURATION))
        self.assertEqual(
            output_streams["video"]["nb_read_frames"],
            source_streams["video"]["nb_read_frames"],
        )
        self.assertEqual(output_streams["video"]["codec_name"], "h264")
        self.assertEqual(output_streams["audio"]["codec_name"], "aac")
        self.assertEqual(
            output_streams["audio"]["nb_read_frames"],
            source_streams["audio"]["nb_read_frames"],
        )
        self.assertAlmostEqual(float(output_info["format"]["duration"]), DURATION, delta=0.04)

        frame_count, flashes = flash_onsets(output)
        audio_samples = decoded_audio(output)
        self.assertEqual(frame_count, FPS * DURATION)
        self.assertEqual(flashes, list(MARKERS))
        self.assertEqual(tone_onsets(audio_samples), list(MARKERS))
        np.testing.assert_array_equal(audio_samples, decoded_audio(self.source))
        run_ffmpeg("-i", output, "-f", "null", "-")

    def test_mux_failure_removes_temporary_files(self):
        output = self.directory / "failed.mp4"
        with patch.object(main, "mux_audio", side_effect=RuntimeError("mux failed")):
            with self.assertRaisesRegex(RuntimeError, "mux failed"):
                main.convert_video(self.source, output, 40)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.directory.glob(".failed.*.mp4")), [])
        self.assertTrue(self.source.is_file())

    def test_encoder_failure_is_reported(self):
        output = self.directory / "missing-folder" / "out.mp4"
        writer = main.FrameWriter(output, FPS, (64, 64))
        self.addCleanup(writer.abort)
        with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
            writer.write(np.zeros((64, 64, 3), np.uint8))
            writer.close()

    def test_existing_output_is_preserved(self):
        output = self.directory / "existing.mp4"
        output.write_bytes(b"existing output")
        with self.assertRaisesRegex(ValueError, "Output already exists"):
            main.convert_video(self.source, output, 40)
        self.assertEqual(output.read_bytes(), b"existing output")

    def test_mov_pcm_audio_is_converted_to_aac(self):
        source = self.directory / "pcm.mov"
        output = self.directory / "pcm_ascii.mp4"
        run_ffmpeg("-y", "-i", self.source, "-c:v", "copy", "-c:a", "pcm_s16le", source)
        main.convert_video(source, output, 40)

        streams = {s["codec_type"]: s for s in probe(output)["streams"]}
        self.assertEqual(streams["video"]["nb_read_frames"], str(FPS * DURATION))
        self.assertEqual(streams["audio"]["codec_name"], "aac")
        self.assertEqual(flash_onsets(output)[1], list(MARKERS))
        self.assertEqual(tone_onsets(decoded_audio(output)), list(MARKERS))
        run_ffmpeg("-i", output, "-f", "null", "-")

    def test_silent_portrait_video_keeps_orientation(self):
        source = self.directory / "portrait.mp4"
        output = self.directory / "portrait_ascii.mp4"
        run_ffmpeg(
            "-y", "-i", self.silent, "-vf", "transpose=clock", "-an",
            "-c:v", "mpeg4", source,
        )
        main.convert_video(source, output, 40)

        streams = probe(output)["streams"]
        self.assertEqual(len(streams), 1)
        self.assertEqual(streams[0]["codec_type"], "video")
        self.assertEqual(streams[0]["nb_read_frames"], str(FPS * DURATION))
        capture = cv2.VideoCapture(str(output))
        try:
            width = capture.get(cv2.CAP_PROP_FRAME_WIDTH)
            height = capture.get(cv2.CAP_PROP_FRAME_HEIGHT)
        finally:
            capture.release()
        self.assertGreater(height, width)
        self.assertAlmostEqual(width / height, 90 / 160, delta=0.02)
        run_ffmpeg("-i", output, "-f", "null", "-")

    def test_rotated_mov_metadata_is_applied(self):
        source = self.directory / "rotated.mov"
        output = self.directory / "rotated_ascii.mp4"
        run_ffmpeg(
            "-y", "-i", self.source, "-c", "copy",
            "-metadata:s:v:0", "rotate=90", source,
        )
        main.convert_video(source, output, 40)

        capture = cv2.VideoCapture(str(output))
        try:
            self.assertGreater(
                capture.get(cv2.CAP_PROP_FRAME_HEIGHT),
                capture.get(cv2.CAP_PROP_FRAME_WIDTH),
            )
        finally:
            capture.release()
        self.assertEqual(tone_onsets(decoded_audio(output)), list(MARKERS))

    def test_other_constant_frame_rates_and_resolutions(self):
        for fps, size in ((24, "320:180"), (60, "128:72")):
            with self.subTest(fps=fps, size=size):
                source = self.directory / f"source_{fps}.mp4"
                output = self.directory / f"converted_{fps}.mp4"
                run_ffmpeg(
                    "-y", "-i", self.silent, "-vf", f"scale={size}",
                    "-r", fps, "-an", "-c:v", "mpeg4", source,
                )
                main.convert_video(source, output, 40)

                source_info = probe(source)
                output_info = probe(output)
                self.assertEqual(
                    output_info["streams"][0]["nb_read_frames"],
                    source_info["streams"][0]["nb_read_frames"],
                )
                self.assertEqual(
                    output_info["streams"][0]["avg_frame_rate"],
                    source_info["streams"][0]["avg_frame_rate"],
                )
                self.assertAlmostEqual(
                    float(output_info["format"]["duration"]),
                    float(source_info["format"]["duration"]), delta=1 / fps,
                )
                run_ffmpeg("-i", output, "-f", "null", "-")

    def test_variable_frame_rate_keeps_timing(self):
        source = self.directory / "variable.mp4"
        output = self.directory / "variable_ascii.mp4"
        # Drop frames unevenly but keep the survivors' timestamps. Both flashes stay.
        kept = "lt(n\\,10)+between(n\\,15\\,39)*not(mod(n\\,3))+gte(n\\,40)"
        run_ffmpeg(
            "-y", "-i", self.source, "-vf", f"select='{kept}'",
            "-fps_mode", "vfr", "-c:v", "mpeg4", "-c:a", "copy", source,
        )
        self.assertLess(int(probe(source)["streams"][0]["nb_read_frames"]), FPS * DURATION)
        main.convert_video(source, output, 40)

        video = probe(output)["streams"][0]
        self.assertEqual(video["avg_frame_rate"], f"{FPS}/1")
        self.assertEqual(video["nb_read_frames"], str(FPS * DURATION))
        self.assertEqual(flash_onsets(output)[1], list(MARKERS))
        self.assertEqual(tone_onsets(decoded_audio(output)), list(MARKERS))
        run_ffmpeg("-i", output, "-f", "null", "-")

    def test_picture_that_starts_after_the_audio_stays_late(self):
        source = self.directory / "late.mp4"
        output = self.directory / "late_ascii.mp4"
        run_ffmpeg(
            "-y", "-itsoffset", "0.5", "-i", self.source, "-i", self.source,
            "-map", "0:v", "-map", "1:a", "-c", "copy", source,
        )
        main.convert_video(source, output, 40)

        starts = {s["codec_type"]: float(s["start_time"]) for s in probe(output)["streams"]}
        self.assertAlmostEqual(starts["video"] - starts["audio"], 0.5, delta=1 / FPS)
        self.assertEqual(tone_onsets(decoded_audio(output)), list(MARKERS))

    def test_timing_plan(self):
        steady = np.arange(300) / 29.97
        self.assertEqual(main.plan_timing(steady, 300 / 29.97, 29.97), (29.97, None))
        # Each gap is only slightly long, but the error adds up over the clip.
        drifting = np.arange(300) / 28.5
        self.assertEqual(main.plan_timing(drifting, 300 / 28.5, 30)[0], 30)
        uneven = np.array([0, 0.1, 0.133, 0.167, 0.5])
        fps, repeats = main.plan_timing(uneven, 0.6, 10)
        self.assertEqual((fps, repeats.tolist()), (30, [3, 1, 1, 10, 3]))
        with self.assertRaisesRegex(ValueError, "not in order"):
            main.plan_timing(np.array([0, 0.5, 0.2]), 0.6, 30)

    def test_corrupt_mp4_is_rejected_without_output(self):
        source = self.directory / "corrupt.mp4"
        output = self.directory / "corrupt_ascii.mp4"
        source.write_bytes(b"not an MP4 file")
        with self.assertRaisesRegex(RuntimeError, "may be corrupt"):
            main.convert_video(source, output, 40)
        self.assertFalse(output.exists())

    def test_custom_characters_and_inversion(self):
        frame = np.array([[[0, 0, 0], [128, 128, 128], [255, 255, 255]]], dtype=np.uint8)
        self.assertEqual(main.frame_to_ascii(frame, 3, 1, " .@"), [" .@"])
        self.assertEqual(main.frame_to_ascii(frame, 3, 1, " .@", invert=True), ["@. "])

    def test_long_character_set_does_not_overflow(self):
        frame = np.array([[[0, 0, 0], [255, 255, 255]]], dtype=np.uint8)
        chars = " " * 258 + "@"
        self.assertEqual(main.frame_to_ascii(frame, 2, 1, chars), [" @"])
        self.assertEqual(main.frame_to_ascii(frame, 2, 1, chars, invert=True), ["@ "])

    def test_glyph_position_does_not_depend_on_neighbors(self):
        font = main.load_font()
        width = math.ceil(font.getlength("M"))
        height = sum(font.getmetrics())
        atlas = main.build_atlas(font, width, height)
        alone = main.render_ascii(["."], atlas)
        beside = main.render_ascii([".@"], atlas)
        np.testing.assert_array_equal(alone[:, :width], beside[:, :width])
        rows_with_ink = np.nonzero(alone.any(axis=(1, 2)))[0]
        self.assertGreater(rows_with_ink.min(), height // 2)
        self.assertEqual((alone.shape[0] % 2, alone.shape[1] % 2), (0, 0))

    def test_color_mode_takes_each_glyph_color_from_its_cell(self):
        font = main.load_font()
        width = math.ceil(font.getlength("M"))
        atlas = main.build_atlas(font, width, sum(font.getmetrics()))
        cells = np.array([[[255, 0, 0], [0, 0, 255]]], dtype=np.uint8)  # BGR: blue, red
        image = main.render_ascii(["@@"], atlas, background=(0, 255, 0), cell_colors=cells)
        left, right = image[:, :width].reshape(-1, 3), image[:, width:2 * width].reshape(-1, 3)
        self.assertGreater(left[:, 0].max(), 200)
        self.assertEqual(left[:, 2].max(), 0)
        self.assertGreater(right[:, 2].max(), 200)
        self.assertEqual(right[:, 0].max(), 0)
        np.testing.assert_array_equal(image[0, 0], [0, 255, 0])

    def test_color_video_through_cli(self):
        source = self.directory / "red.mp4"
        output = self.directory / "red_ascii.mp4"
        run_ffmpeg("-y", "-f", "lavfi", "-i", "color=red:size=160x90:rate=30:duration=1", "-c:v", "mpeg4", source)
        command = [sys.executable, str(Path(main.__file__)), str(source), "--output", str(output), "--color"]
        rejected = subprocess.run([*command, "--foreground", "white"], capture_output=True, text=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertFalse(output.exists())
        subprocess.run(command, capture_output=True, text=True, check=True)
        capture = cv2.VideoCapture(str(output))
        try:
            ok, frame = capture.read()
        finally:
            capture.release()
        self.assertTrue(ok)
        blue, green, red = frame.reshape(-1, 3).mean(axis=0)
        self.assertGreater(red, 3 * max(blue, green, 1))

    def test_custom_colors_and_width_through_cli(self):
        output = self.directory / "custom.mp4"
        subprocess.run(
            [
                sys.executable, str(Path(main.__file__)), str(self.source),
                "--output", str(output), "--width", "20", "--chars", " @",
                "--invert", "--foreground", "#ff0000", "--background", "#0000ff",
            ],
            capture_output=True, text=True, check=True,
        )
        capture = cv2.VideoCapture(str(output))
        try:
            self.assertTrue(capture.isOpened())
            expected_width = 20 * math.ceil(main.load_font().getlength("M"))
            self.assertEqual(capture.get(cv2.CAP_PROP_FRAME_WIDTH), expected_width + expected_width % 2)
            ok, frame = capture.read()
            self.assertTrue(ok)
        finally:
            capture.release()
        red_pixels = (frame[:, :, 2] > 150) & (frame[:, :, 0] < 100)
        blue_pixels = (frame[:, :, 0] > 150) & (frame[:, :, 2] < 100)
        self.assertGreater(np.count_nonzero(red_pixels), 100)
        self.assertGreater(np.count_nonzero(blue_pixels), 100)
        self.assertEqual(probe(output)["streams"][0]["nb_read_frames"], str(FPS * DURATION))
        run_ffmpeg("-i", output, "-f", "null", "-")

    def test_contrast_spreads_midtones(self):
        frame = np.array([[[90] * 3, [128] * 3, [170] * 3]], dtype=np.uint8)
        self.assertEqual(main.frame_to_ascii(frame, 3, 1, " .@"), [" .."])
        self.assertEqual(main.frame_to_ascii(frame, 3, 1, " .@", contrast=4), [" .@"])

    def test_palette_and_font_size_through_cli(self):
        output = self.directory / "paper.mp4"
        subprocess.run(
            [sys.executable, str(Path(main.__file__)), str(self.source), "--output", str(output),
             "--width", "20", "--font-size", "28", "--palette", "paper"],
            capture_output=True, text=True, check=True,
        )
        capture = cv2.VideoCapture(str(output))
        try:
            ok, frame = capture.read()
        finally:
            capture.release()
        self.assertTrue(ok)
        width = 20 * math.ceil(main.load_font(size=28).getlength("M"))
        self.assertEqual(frame.shape[1], width + width % 2)
        # The source starts black: inverted on paper, that is dense dark ink on a light page.
        dark = np.count_nonzero(frame.max(axis=2) < 80)
        self.assertGreater(dark, frame.shape[0] * frame.shape[1] // 20)
        self.assertGreater(int(frame[0, 0].min()), 180)  # light page; exact color varies by encoder

    def test_progress_line(self):
        self.assertEqual(main.progress_line(30, 120, 1.0), "Frames: 30/120 (25%)  30 fps  0:03 left")
        self.assertEqual(main.progress_line(121, 120, 1.0), "Frames: 121/121 (100%)  121 fps  0:00 left")
        self.assertEqual(main.progress_line(5, None, 0.0), "Frames: 5  0 fps")

    def test_cli_reports_progress_and_summary(self):
        output = self.directory / "summary.mp4"
        completed = subprocess.run(
            [sys.executable, str(Path(main.__file__)), str(self.source), "--output", str(output), "--width", "20"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("Frames: 60/60 (100%)", completed.stdout)
        self.assertIn("Done: 60 frames in", completed.stdout)
        self.assertIn(f"Output: {output} (", completed.stdout)

    def test_invalid_render_options_leave_no_output(self):
        invalid_options = (
            {"columns": 0, "message": "--width"},
            {"chars": "", "message": "--chars"},
            {"chars": "@", "message": "--chars"},
            {"chars": " .é", "message": "--chars"},
            {"foreground": "not-a-color", "message": "--foreground"},
            {"background": "#ffffffff", "message": "--background"},
            {"font_size": 2, "message": "--font-size"},
            {"contrast": 0, "message": "--contrast"},
            {"contrast": float("nan"), "message": "--contrast"},
        )
        for index, options in enumerate(invalid_options):
            with self.subTest(options=options):
                output = self.directory / f"invalid_{index}.mp4"
                columns = options.get("columns", 40)
                kwargs = {key: value for key, value in options.items() if key not in ("columns", "message")}
                with self.assertRaisesRegex(ValueError, options["message"]):
                    main.convert_video(self.source, output, columns, **kwargs)
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
