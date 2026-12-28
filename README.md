# ASCII video converter

This command-line tool converts an MP4 or MOV file into an MP4 made of ASCII characters. It keeps the first audio track if the source has one. Both constant and variable frame rates work. By default, the characters are white on a black background.

## Set up

```bash
git clone https://github.com/mingeun-shin/asciiVids-public.git
cd asciiVids-public
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows, activate the environment with `.venv\Scripts\activate` in Command Prompt or `.venv\Scripts\Activate.ps1` in PowerShell.

## Run

```bash
python main.py input.mov --output output.mp4 --width 120
```

`--width` sets the number of characters per row. The default is 120. Without `--output`, the converter writes `INPUT_ascii.mp4` next to the source. It refuses to overwrite an existing file. While converting, it shows the percentage done, the speed and the time left, then a summary with the output's size.

The converter looks for the Menlo, DejaVu Sans Mono or Consolas font. If it can't find one, pass `--font /path/to/monospace.ttf`.

## Change the style

This command changes the width, the characters and both colors:

```bash
python main.py input.mov --output output.mp4 --width 80 --chars ' .oO@' --invert --foreground '#00ff99' --background '#101820'
```

- `--chars` takes at least two printable ASCII characters, ordered from darkest to brightest. The default is `" .:-=+*#%@"`.
- `--invert` reverses the order, so bright areas get the sparse characters.
- `--foreground` and `--background` take a color name or an RGB hex value.

Three more options:

```bash
python main.py input.mov --output output.mp4 --palette amber --font-size 20 --contrast 1.5
```

- `--palette` picks preset colors: `classic` (default), `green`, `amber` or `paper`. `paper` is dark ink on a light page, so it also reverses the character order. `--foreground` and `--background` override the preset.
- `--font-size` (6 to 72, default 14) sets the glyph size. Larger sizes give a higher-resolution video with the same number of characters.
- `--contrast` above 1 pushes dark and bright areas further apart, which helps flat footage. It changes which characters are picked, not the colors in `--color` mode.

`--color` gives each character the average color of the part of the source it covers:

```bash
python main.py input.mov --output output.mp4 --color
```

Brightness still picks the character, so dark areas stay dim. You can combine `--color` with `--background`, `--chars` and `--invert`. You can't combine it with `--foreground`.

## How the conversion works

1. **Brightness picks the character.** The converter averages each cell of the source to a gray value from 0, which is black, to 255, which is white. It scales that value to a position in the character list. Brighter cells get denser characters.
2. **The row count allows for tall characters.** A character cell is taller than it is wide. The converter multiplies the row count by the cell's width divided by its height, so the output keeps about the same shape as the source.
3. **Frame timing stays the same.** With a constant frame rate, the converter writes one output frame for each source frame, at the source's rate. Phones and screen recorders often use a variable rate, where some frames stay on screen longer than others. For those, the converter reads every frame's timestamp and writes at a steady 24, 25, 30, 50 or 60 fps, repeating each frame for as long as it was originally shown.

## How audio stays in sync

The converter first writes a temporary video with no sound. A bundled copy of FFmpeg then combines that video with the source's first audio track into one MP4. FFmpeg copies the audio if MP4 supports its codec. Otherwise it converts the audio to AAC.

## Limits

- Variable-rate input becomes constant-rate output, so a frame change can move by up to half an output frame. Frames that arrive closer together than the output rate allows are dropped.
- OpenCV decodes the video, so the formats you can open depend on the codecs OpenCV has on your machine.

## Benchmark

The [benchmark instructions](benchmarks/README.md) explain how to measure conversion speed on your machine.
