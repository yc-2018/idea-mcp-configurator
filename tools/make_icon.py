# -*- coding: utf-8 -*-
"""生成应用图标 assets/app.ico（蓝底圆角 + 白色 IJ）。"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"
OUT.mkdir(exist_ok=True)

BLUE = (37, 99, 235)
SIZE = 256
SCALE = 4  # 先画大图再缩小，边缘更干净


def font(size):
    for name in ("ariblk.ttf", "arialbd.ttf", "segoeuib.ttf", "arial.ttf"):
        path = Path("C:/Windows/Fonts") / name
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def render():
    side = SIZE * SCALE
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle([0, 0, side - 1, side - 1],
                          radius=int(side * 0.22), fill=BLUE)
    text = "IJ"
    fnt = font(int(side * 0.52))
    box = draw.textbbox((0, 0), text, font=fnt)
    width = box[2] - box[0]
    height = box[3] - box[1]
    draw.text(((side - width) / 2 - box[0], (side - height) / 2 - box[1]),
              text, font=fnt, fill=(255, 255, 255, 255))
    return image.resize((SIZE, SIZE), Image.LANCZOS)


def main():
    base = render()
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(OUT / "app.ico", format="ICO", sizes=sizes)
    base.save(OUT / "app.png", format="PNG")
    print("wrote", OUT / "app.ico")


if __name__ == "__main__":
    main()
