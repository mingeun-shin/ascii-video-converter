# ASCII Video Converter

[![tests](https://github.com/mingeun-shin/ascii-video-converter/actions/workflows/tests.yml/badge.svg)](https://github.com/mingeun-shin/ascii-video-converter/actions/workflows/tests.yml)

This command-line tool converts an MP4 or MOV file into an H.264 MP4 made of ASCII characters. It keeps the first audio track if the source has one, and it accepts both constant and variable frame rates.

![Three orbiting spheres on the left and their colored ASCII version on the right](demo/demo.gif)

The source is on the left and the `--color` output is on the right. `python demo/make_demo.py` rebuilds this clip.

## Set up

```bash
git clone https://github.com/mingeun-shin/ascii-video-converter.git
cd ascii-video-converter
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows, use `python` instead of `python3`. Activate the environment with `.venv\Scripts\activate` in Command Prompt or `.venv\Scripts\Activate.ps1` in PowerShell.

## Run

```bash
python main.py input.mov --output output.mp4
```

Without `--output`, the converter writes `INPUT_ascii.mp4` next to the source. It never overwrites an existing file. While it runs, it prints the percentage done, the speed and the time left. At the end, it prints the output's path, dimensions and size.

## Options

| Option | What it does | Default |
| --- | --- | --- |
| `--output PATH` | Sets the output file. The name must end in `.mp4`. | `INPUT_ascii.mp4` |
| `--width N` | Sets the number of characters per row. | 120 |
| `--chars TEXT` | Sets the characters, ordered from darkest to brightest. Needs at least two printable ASCII characters. | `" .:-=+*#%@"` |
| `--invert` | Reverses the character order. | off |
| `--color` | Colors each character from the source video. | off |
| `--palette NAME` | Picks preset colors: `classic`, `green`, `amber` or `paper`. | `classic`, white on black |
| `--foreground COLOR` | Sets the text color by name or RGB hex value. Overrides the palette. | from the palette |
| `--background COLOR` | Sets the background color by name or RGB hex value. Overrides the palette. | from the palette |
| `--contrast N` | Values above 1 push dark and bright areas further apart, which helps flat footage. | 1.0 |
| `--font-size N` | Sets the character size, from 6 to 72. A larger size gives a higher-resolution video. | 14 |
| `--font PATH` | Uses a specific monospace font file. | Menlo, DejaVu Sans Mono or Consolas |

For example:

```bash
python main.py input.mov --output amber.mp4 --width 80 --palette amber --contrast 1.5
python main.py input.mov --output color.mp4 --color --background '#101820'
```

Some options interact:

- `paper` draws dark text on a light page, so it also reverses the character order. Adding `--invert` reverses it back.
- You can't combine `--color` with `--foreground`. With `--color`, a palette changes only the background and, for `paper`, the character order.
- `--contrast` changes which characters the converter picks. It doesn't change the colors from `--color`.

## How the conversion works

1. **Brightness picks the character.** The converter averages each cell of the source to a gray value from 0, which is black, to 255, which is white. It scales that value to a position in the character list.
2. **The row count allows for tall characters.** A character cell is taller than it is wide. The converter multiplies the row count by the cell's width divided by its height, so the output keeps about the same shape as the source.
3. **Each frame keeps its timing.** With a constant frame rate, the converter writes one output frame for each source frame. Phones and screen recorders often use a variable rate, where some frames stay on screen longer than others. For those files, the converter reads every frame's timestamp and writes at 24, 25, 30, 50 or 60 fps. It repeats each frame to cover the time it was on screen.

## How audio stays in sync

A bundled copy of FFmpeg encodes the frames into a temporary H.264 video with no sound. It then combines that video with the source's first audio track. If the picture in the source starts after the audio, the output keeps that delay. FFmpeg copies the audio if MP4 supports its codec. Otherwise it converts the audio to AAC.

## Limits

- Variable-rate input becomes constant-rate output, so a frame change can move by up to half an output frame. The converter may drop frames that arrive closer together than the output rate allows.
- OpenCV decodes the video, so the formats you can open depend on the codecs OpenCV has on your machine.

## Tests

```bash
python -m unittest discover -s tests
```

GitHub Actions runs the tests with Python 3.12 on Linux, macOS and Windows for every push.

## Benchmark

The [benchmark instructions](benchmarks/README.md) explain how to measure conversion speed on your machine. The [performance record](PERFORMANCE.md) lists the measured speed and file size improvements.
