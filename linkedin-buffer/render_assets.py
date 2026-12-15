#!/usr/bin/env python3
"""Render two separate, original 1200x627 LinkedIn image cards from the weekly queue."""
from __future__ import annotations

import json
import re
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
QUEUE_FILE = ROOT / "linkedin-buffer" / "queue.json"
ASSET_ROOT = ROOT / "linkedin-buffer" / "assets"
WIDTH, HEIGHT = 1200, 627

THEMES = {
    "product": ((11, 25, 45), (24, 94, 105), (95, 220, 195)),
    "engineering": ((20, 26, 55), (71, 61, 132), (160, 174, 255)),
    "collaboration": ((26, 40, 57), (12, 104, 119), (255, 195, 115)),
}


def load_font(size: int, bold: bool = False):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for path in paths:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            pass
    return ImageFont.load_default()


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in str(text).split():
        candidate = f"{current} {word}".strip()
        if current and draw.textbbox((0, 0), candidate, font=fnt)[2] > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", str(value)).strip("-").lower()[:64] or "linkedin-post"


def render_card(post: dict, destination: Path) -> None:
    theme = str(post.get("image_theme", "product")).lower()
    start, end, accent = THEMES.get(theme, THEMES["product"])
    image = Image.new("RGB", (WIDTH, HEIGHT))
    pixels = image.load()

    for y in range(HEIGHT):
        factor = y / (HEIGHT - 1)
        color = tuple(int(start[i] * (1 - factor) + end[i] * factor) for i in range(3))
        for x in range(WIDTH):
            pixels[x, y] = color

    draw = ImageDraw.Draw(image)
    # Large restrained geometric accents, with no external stock imagery.
    draw.ellipse((875, -190, 1320, 255), fill=tuple(min(255, v + 10) for v in end))
    draw.ellipse((825, 395, 1295, 865), fill=tuple(max(0, v - 7) for v in end))
    draw.rounded_rectangle((64, 56, 430, 111), radius=25, fill=(255, 255, 255))
    label = str(post.get("image_label", "PRODUCT NOTES")).upper()[:32]
    draw.text((88, 70), label, font=load_font(21, True), fill=(18, 42, 62))

    heading = str(post["image_headline"])
    subheading = str(post["image_subtitle"])
    heading_font = load_font(58, True)
    y = 174
    for line in wrap(draw, heading, heading_font, 690)[:3]:
        draw.text((68, y), line, font=heading_font, fill=(255, 255, 255))
        y += 74

    y += 10
    sub_font = load_font(27)
    for line in wrap(draw, subheading, sub_font, 650)[:3]:
        draw.text((72, y), line, font=sub_font, fill=(230, 240, 246))
        y += 41

    # Minimal product/idea motif on the right.
    draw.rounded_rectangle((820, 185, 1128, 460), radius=32, fill=(250, 252, 255))
    draw.rounded_rectangle((846, 210, 1102, 255), radius=14, fill=accent)
    draw.text((868, 223), "A PRACTICAL TAKEAWAY", font=load_font(15, True), fill=(19, 40, 60))
    items = [
        str(post.get("image_point_1", "Start with the user")),
        str(post.get("image_point_2", "Keep the workflow clear")),
        str(post.get("image_point_3", "Measure what improves")),
    ]
    row_y = 292
    for item in items:
        draw.ellipse((855, row_y + 7, 873, row_y + 25), fill=accent)
        short = item[:30]
        draw.text((889, row_y), short, font=load_font(17, True), fill=(31, 51, 67))
        row_y += 56

    draw.line((68, 563, 1130, 563), fill=(255, 255, 255), width=2)
    draw.text((70, 582), "PRODUCT THINKING  •  BUILDING IN PUBLIC  •  OPEN TO COLLABORATION", font=load_font(15, True), fill=(223, 237, 244))

    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, format="JPEG", quality=92, optimize=True, progressive=True)


def main() -> None:
    queue = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
    week_start = str(queue.get("week_start", "")).strip()
    posts = queue.get("posts", [])
    if queue.get("status") != "ready" or not week_start or len(posts) != 2:
        raise SystemExit("Queue must be ready and contain exactly two posts.")
    for post in posts:
        required = ("post_key", "text", "schedule_at", "image_label", "image_headline", "image_subtitle", "image_theme")
        missing = [key for key in required if not str(post.get(key, "")).strip()]
        if missing or post.get("status") != "ready":
            raise SystemExit(f"Invalid queue item {post.get('post_key')}: missing={missing}, status={post.get('status')}")
        output = ASSET_ROOT / week_start / f"{slug(post['post_key'])}.jpg"
        render_card(post, output)
        print(f"[OK] Rendered {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
