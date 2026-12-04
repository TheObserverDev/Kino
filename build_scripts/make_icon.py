from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


def generate_kino_icons(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    size = 512
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    # Dark GitHub-slate rounded card matching TheObserverDev / TraceLens family
    d.rounded_rectangle([16, 16, 496, 496], radius=108, fill=(17, 22, 29, 255), outline=(48, 54, 61, 255), width=14)

    # Subtle cinema film-frame accent bars top & bottom
    bar_color = (48, 54, 61, 255)
    for x in range(84, 428, 72):
        d.rounded_rectangle([x, 58, x + 42, 82], radius=8, fill=bar_color)
        d.rounded_rectangle([x, 430, x + 42, 454], radius=8, fill=bar_color)

    # Outer glowing cinema lens ring
    d.ellipse([112, 112, 400, 400], outline=(88, 166, 255, 255), width=22)

    # Crisp luminous play triangle centered inside ring
    tri = [(214, 174), (214, 338), (346, 256)]
    d.polygon(tri, fill=(230, 237, 243, 255))
    # Subtle accent highlight edge
    d.line([(214, 174), (346, 256)], fill=(88, 166, 255, 255), width=10)

    png_path = out_dir / "kino_512.png"
    ico_path = out_dir / "kino.ico"
    im.save(png_path, format="PNG")
    im.save(ico_path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"GENERATED {png_path} and {ico_path}")


if __name__ == "__main__":
    generate_kino_icons(Path(__file__).resolve().parent)
