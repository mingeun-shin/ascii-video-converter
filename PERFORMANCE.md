# Performance record

These are the measured improvements to ASCII Video Converter, as of December 2026.

## Summary

| Change | Measure | Before | After | Result |
| --- | --- | --- | --- | --- |
| Glyph caching | Benchmark total time | 19.7s | 7.6s | 2.6 times as fast |
| Glyph caching | Character drawing time | 11.7s | 0.6s | About 20 times as fast |
| Glyph caching | Frames converted per second | 33 | 85 | 2.6 times as fast |
| H.264 output | Benchmark output size | 26.7 MB | 3.7 MB | 86% smaller |
| H.264 output | 68-second clip output size | 113.0 MB | 11.8 MB | 90% smaller |

H.264 did not make the benchmark faster. The total went from 7.6s to 8.1s, or 80 frames per second.

## What changed

**Glyph caching.** The converter used to draw text with Pillow on every frame. It now draws each character once, stores it, and copies the stored images into each frame. The same change stopped rows of text from jumping up and down.

**H.264 output.** The converter used to encode with OpenCV's MPEG-4 Part 2 encoder. It now sends frames to FFmpeg, which encodes H.264 with the `libx264` encoder at CRF 23 and the `veryfast` preset.

## Current benchmark

| Case, 120 characters wide at 30 fps | Frames converted per second |
| --- | --- |
| 720p input | 109 |
| 1080p input | 69 |

With `--color`, the 12-case total is 16.2s, against 8.1s in black and white.

## Reliability checks

- 23 automated tests cover timing, audio sync, rotation, rendering options and failure cleanup.
- GitHub Actions is set up to run the tests on Linux, macOS and Windows.
- In a variable frame rate test with random timing jitter, the largest timing shift was 7 ms. Half an output frame at 30 fps is about 17 ms.
- AAC audio is copied without re-encoding. A test checks that the decoded samples are identical.

## How these were measured

- The benchmark converts 12 synthetic cases, 648 frames in total. It uses 720p and 1080p inputs, at 24 and 30 fps, at 80, 120 and 160 characters wide.
- It ran on an Apple silicon Mac with Python 3.12.1. Each case ran once, so run-to-run variation is unknown.
- The 68-second clip is a single real recording at 29.97 fps, converted once with each encoder.
- The two encoders use different quality settings. I compared the output by eye and did not use a quality metric.
- The jitter figure comes from a one-time check on a generated video, not from the automated tests or a phone recording.

To run the benchmark, see [benchmarks/README.md](benchmarks/README.md). The latest raw results are in [benchmarks/baseline.json](benchmarks/baseline.json).
