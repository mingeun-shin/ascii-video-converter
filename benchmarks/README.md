# Conversion benchmark

Run from the repository root after installing `requirements.txt`:

```bash
python benchmarks/benchmark.py
```

The script generates two-second synthetic MP4s with AAC audio at 720p and 1080p, each at 24 and 30 fps. It converts each input at 80, 120, and 160 columns. It prints a fresh temporary directory containing input and output videos plus `results.json`. You can pass `--output-dir` to use a fresh directory of your choice outside Git. The benchmark does not delete existing files.

Each conversion runs in a separate Python process so peak resident memory is measured per case where the operating system exposes it. Timers wrap OpenCV frame reads, writes to the FFmpeg encoder, ASCII mapping, glyph rendering, the frame-timing check, and FFmpeg audio muxing. Encoding time includes waiting for the encoder to finish. FFmpeg runs as a separate process, so peak memory does not include it. `other` includes setup and image/array conversion. These are in-process Python wall-clock measurements; native codecs can buffer work internally, and interpreter startup is excluded. Input generation and output inspection are excluded from conversion time. The script checks frame count, duration, audio presence, and full output decoding after each timed conversion. Results depend on the computer, installed library versions, and background load. The baseline is one run per case, so it does not estimate run-to-run variation.

The measured baseline for this project is in [baseline.json](baseline.json). Generated videos are kept locally.

Caching glyphs and tiling them, instead of drawing text with Pillow on every frame, reduced the 12-case total on the baseline machine from 19.7s to 7.6s. Rendering alone fell from 11.7s to 0.6s. Those runs used the earlier MPEG-4 Part 2 encoder.

Switching to H.264 reduced the 12 outputs from 26.7 MB to 3.7 MB in total. The total time went from 7.6s to 8.1s.

Pass `--color` to benchmark source-colored output. On the baseline machine the 12-case total in that mode was 16.2s, against 8.1s for monochrome.
