# ASCII video MVP

Convert a local, constant-frame-rate MP4 or MOV into an ASCII MP4, preserving the first audio track when present. The default style is white characters on black.

## Set up

```bash
git clone https://github.com/mingeun-shin/asciiVids-public.git
cd asciiVids-public
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows, activate with `.venv\Scripts\activate` (Command Prompt) or `.venv\Scripts\Activate.ps1` (PowerShell).

## Run

```bash
python main.py input.mov --output output.mp4 --width 120
```

`--width` is the number of characters per row. The output defaults to `INPUT_ascii.mp4` next to the source. Existing output files are refused. The app looks for Menlo, DejaVu Sans Mono, or Consolas; pass `--font /path/to/monospace.ttf` if needed.

Customize the character grid and its two colors:

```bash
python main.py input.mov --output output.mp4 --width 80 --chars ' .oO@' --invert --foreground '#00ff99' --background '#101820'
```

Add `--color` to give each character the average color of the part of the source it covers. Brightness still picks the character, so dark areas stay dim. It works with `--background`, `--chars`, and `--invert`, but not with `--foreground`.

```bash
python main.py input.mov --output output.mp4 --color
```

`--chars` takes at least two printable ASCII characters, ordered from darkest to brightest. `--invert` reverses the brightness mapping. Foreground and background accept RGB color names or hex values. Defaults remain 120 columns, `" .:-=+*#%@"`, white text, and a black background.

The converter checks frame timestamps and accepts constant-frame-rate sources. It uses a bundled FFmpeg binary to add the first audio track, if present; audio is copied when MP4 supports its codec and otherwise converted to AAC. MP4/MOV video decoding still depends on the codecs available to OpenCV on your machine.

Variable-frame-rate input is rejected because the current writer assigns every frame the same duration. See [benchmark instructions](benchmarks/README.md) to measure conversion speed locally.

## Three ideas worth understanding

1. **Brightness mapping:** grayscale gives one value from 0 (black) to 255 (white) per sampled cell. Scaling that value to `0..9` selects a character from `" .:-=+*#%@"`. Dense characters represent bright areas.
2. **Aspect ratio:** letters are taller than they are wide. The row count includes `cell_width / cell_height` so the rendered picture keeps roughly the source's shape.
3. **Timing:** each decoded frame becomes exactly one output frame, and the writer uses the input's reported FPS. For a constant-frame-rate input, the duration stays approximately the same.

## How audio stays in sync

The ASCII renderer makes a temporary silent video. FFmpeg then **muxes** that video with the source's first audio track: muxing means placing video and audio streams into one MP4 file. For a constant-frame-rate source, frame 0 is shown at time 0, frame 1 at 1/FPS, and so on, while the audio keeps its original timestamps. A variable-frame-rate source can have uneven gaps between frames, so assigning every frame the same gap can change the visual timing; that case is not supported yet.
