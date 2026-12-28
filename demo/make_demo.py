"""Rebuild demo/demo.gif: a generated scene beside its ASCII version.

Run from the repository root with: python demo/make_demo.py
"""

import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import ffmpeg_binaries
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402

WIDTH, HEIGHT, FPS, SECONDS = 480, 270, 12, 4


def scene(turn):
    """Draw three lit spheres circling; turn runs from 0 to 1 for one seamless loop."""
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    image = np.zeros((HEIGHT, WIDTH, 3), np.float32) + (y / HEIGHT)[..., None] * (60, 25, 15)
    angles = 2 * np.pi * (turn + np.arange(3) / 3)
    # Colors are BGR. Spheres further back are drawn first and look smaller.
    spheres = zip(angles, ((60, 80, 255), (90, 230, 90), (255, 170, 50)))
    for angle, color in sorted(spheres, key=lambda s: np.sin(s[0])):
        depth = np.sin(angle)
        radius = 62 + 22 * depth
        dx = (x - WIDTH / 2 - 150 * np.cos(angle)) / radius
        dy = (y - HEIGHT / 2 - 35 * depth) / radius
        inside = dx * dx + dy * dy < 1
        dz = np.sqrt(np.clip(1 - dx * dx - dy * dy, 0, 1))
        light = np.clip(-0.5 * dx - 0.6 * dy + 0.62 * dz, 0, 1)
        shade = (0.35 + 0.75 * light)[..., None] * color + (light ** 20)[..., None] * 200
        image[inside] = shade[inside]
    return np.clip(image, 0, 255).astype(np.uint8)


def build(output):
    with tempfile.TemporaryDirectory() as directory:
        source, converted = Path(directory, "source.mp4"), Path(directory, "ascii.mp4")
        writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (WIDTH, HEIGHT))
        for frame in range(FPS * SECONDS):
            writer.write(scene(frame / (FPS * SECONDS)))
        writer.release()
        main.convert_video(source, converted, 80, color=True, contrast=1.3)
        # Source on the left, ASCII on the right, with a palette made for these colors.
        graph = (
            f"[1:v]scale={WIDTH}:{HEIGHT}[b];[0:v][b]hstack,split[x][y];"
            "[x]palettegen=max_colors=128[p];[y][p]paletteuse=dither=none"
        )
        subprocess.run(
            [str(ffmpeg_binaries.FFMPEG_PATH), "-v", "error", "-y", "-i", str(source),
             "-i", str(converted), "-filter_complex", graph, "-loop", "0", str(output)],
            check=True,
        )


if __name__ == "__main__":
    build(Path(__file__).with_name("demo.gif"))
