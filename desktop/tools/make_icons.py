# -*- coding: utf-8 -*-
"""生成应用图标：assets/icon.png（1024）、icon.ico（Windows）、icon.icns（macOS，需 iconutil）。
图标与界面左上角的 DF 标识一致：蓝紫渐变圆角方块 + 白色 DF。"""

import os
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "assets")
os.makedirs(OUT, exist_ok=True)


def _font(size):
    for f in ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf",
              "C:\\Windows\\Fonts\\segoeuib.ttf", "C:\\Windows\\Fonts\\arialbd.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                pass
    return ImageFont.load_default(size=size)


def draw(size=1024):
    s = size
    # macOS 图标规范：内容区约占 82%，四周留透明边
    pad = int(s * 0.09)
    grad = Image.new("RGB", (s, s))
    a, b = (0x4f, 0x7c, 0xff), (0x8f, 0x6b, 0xff)
    px = grad.load()
    for y in range(s):
        for x in range(s):
            t = (x + y) / (2 * s)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, s - pad, s - pad], radius=int(s * 0.2), fill=255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    f = _font(int(s * 0.36))
    box = d.textbbox((0, 0), "DF", font=f)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((s - w) / 2 - box[0], (s - h) / 2 - box[1]), "DF", font=f, fill="white")
    return img


def main():
    img = draw(1024)
    img.save(os.path.join(OUT, "icon.png"))
    img.save(os.path.join(OUT, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    if sys.platform == "darwin" and shutil.which("iconutil"):
        iset = os.path.join(OUT, "icon.iconset")
        os.makedirs(iset, exist_ok=True)
        for n in (16, 32, 128, 256, 512):
            img.resize((n, n), Image.LANCZOS).save(os.path.join(iset, f"icon_{n}x{n}.png"))
            img.resize((n * 2, n * 2), Image.LANCZOS).save(os.path.join(iset, f"icon_{n}x{n}@2x.png"))
        subprocess.check_call(["iconutil", "-c", "icns", iset, "-o", os.path.join(OUT, "icon.icns")])
        shutil.rmtree(iset)
    print("icons ->", OUT, os.listdir(OUT))


if __name__ == "__main__":
    main()
