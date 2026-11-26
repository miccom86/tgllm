"""Genera avatar originali (cerchio colorato + iniziale) per gli amici in avatars/<Nome>.png.
Poi caricali su Telegram: @BotFather -> /setuserpic -> scegli il bot -> invia l'immagine.
Uso: pip install pillow && python -m tools.make_avatars
"""
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

SIZE = 512
FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


def font(size: int):
    for p in FONTS:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)  # Pillow >= 10.1


def main() -> None:
    cfg = yaml.safe_load(Path("friends.yaml").read_text(encoding="utf-8"))
    out = Path("avatars")
    out.mkdir(exist_ok=True)
    for f in cfg["friends"]:
        img = Image.new("RGB", (SIZE, SIZE), f.get("color", "#555555"))
        d = ImageDraw.Draw(img)
        # anello bianco attorno alla lettera
        pad = 56
        d.ellipse([pad, pad, SIZE - pad, SIZE - pad], outline="white", width=14)
        d.text((SIZE / 2, SIZE / 2), f["name"][0].upper(), font=font(280), fill="white", anchor="mm")
        img.save(out / f"{f['name']}.png")
        print("creato", out / f"{f['name']}.png")


if __name__ == "__main__":
    main()
