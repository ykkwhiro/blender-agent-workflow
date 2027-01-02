"""Build private reference / baseline / candidate panels from verified receipts."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

from studio.api import data, digest, jsonfile, need
from . import quality
from .project import load


def panel(paths, labels, out, crop=None):
    images = []
    for path in paths:
        with Image.open(path) as source:
            rgba = source.convert("RGBA")
        background = Image.new("RGBA", rgba.size, "#fafafa")
        background.alpha_composite(rgba)
        images.append(background.convert("RGB"))
    need(len({im.size for im in images}) == 1, "COMPARE_SIZE")
    if crop:
        x, y, w, h = crop
        need(
            min(x, y) >= 0
            and min(w, h) > 0
            and x + w <= images[0].width
            and y + h <= images[0].height,
            "COMPARE_CROP",
        )
        images = [im.crop((x, y, x + w, y + h)) for im in images]
    w, h = images[0].size
    sheet = Image.new("RGB", (w * len(images), h + 24), "#202020")
    draw = ImageDraw.Draw(sheet)
    for i, (label, im) in enumerate(zip(labels, images, strict=True)):
        draw.text((w * i + 4, 4), label, fill="white")
        sheet.paste(im, (w * i, 24))
    with out.open("xb") as f:
        sheet.save(f, format="PNG")
    return digest(out)


def compare(project, receipt, dest, crop=None):
    base, candidate, job = (receipt[k] for k in ("basis", "candidate", "job"))
    key = quality.check(project, receipt, base, candidate, job)
    dest.mkdir(mode=0o700)
    labels = ["reference", "basis", "candidate"]
    panels = {}
    for row in receipt["conditions"]:
        c = row["condition"]
        ref = quality.check_reference(c)
        paths = [ref] + [row["images"][label]["file"] for label in labels[1:]]
        panels[c["name"]] = panel(paths, labels, dest / (c["name"] + ".png"), crop)
    need(
        quality.check(project, receipt, base, candidate, job) == key, "RECEIPT_CHANGED"
    )
    (dest / "comparison.json").write_bytes(
        data(dict(receipt_sha256=key, panels=panels, crop=crop, columns=labels))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--crop", nargs=4, type=int, metavar=("X", "Y", "W", "H"))
    args = parser.parse_args()
    compare(load(args.config), jsonfile(args.receipt), args.dest, args.crop)
