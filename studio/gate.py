"""Two observations by the same reviewer. Only the controller holds the key initially."""

from .api import data, need, sha

AXES = ("target_shape", "target_appearance", "neighbor_shape", "neighbor_appearance")


def text(value):
    need(type(value) is str and 0 < len(value.strip()) <= 1024, "REASON_REQUIRED")
    return value.strip()


def public_pixels(src):
    from PIL import Image
    with Image.open(src) as im:
        need(im.format == "PNG" and im.n_frames == 1 and im.width*im.height <= 32000000,
             "REVIEW_PNG")
        # Rebuild pixels only. Drop EXIF, profiles, comments and source paths.
        pixels = im.convert("RGB").tobytes()
        return Image.frombytes("RGB", im.size, pixels)


def clean_png(src, dest):
    image = public_pixels(src)
    image.save(dest)
    return image.size


def template(public, index):
    return dict(index=index, features=[{axis: dict(pick="", reason="") for axis in AXES}
                                      for _ in public["features"]])


def rows(values, count):
    need(type(values) is list and len(values) == count, "MISSING_FEATURE")
    for row in values:
        need(type(row) is dict and set(row) == set(AXES), "MISSING_AXIS")
        for axis in AXES:
            yield axis, row[axis]


def observe(c, record):
    need(set(record) == {"index", "features"} and record["index"] == c["index"],
         "WRONG_BLIND_SET")
    for _, item in rows(record["features"], c["count"]):
        need(set(item) == {"pick", "reason"} and item["pick"] in ("A", "B", "tie", "unclear"),
             "BLIND_PICK")
        text(item["reason"])


def approve(c, record, assessment, key, index):
    """No aggregate scores. A clear loss or uncertainty anywhere prevents approval."""
    need(record and assessment, "HOLD_MISSING_RECORD")
    observe(c, record)
    need(sha(data(key)) == c["key"] and sha(data(index)) == c["index"], "WRONG_KEY")
    required = c.get("required_axis")
    if required is not None:
        need(required in ("target_shape", "target_appearance")
             and index["features"][0].get("recover") == required
             and all(f.get("recover") is None for f in index["features"][1:]),
             "RECOVERY_AXIS")
    improved = False
    recovered = False
    for i, (axis, result) in enumerate(rows(assessment, c["count"])):
        n = i // len(AXES)
        prior = record["features"][n][axis]["pick"]
        need(prior in (key["candidate"], "tie"), "HOLD_BLIND_" + axis)
        need(set(result) == {"current", "best", "reason"}, "COMPARISON_REQUIRED")
        text(result["reason"])
        need(result["current"] in ("equal", "better"), "HOLD_CURRENT_" + axis)
        if "best" in index["features"][n]:
            # A declared recovery target may still lag the prior best, but only
            # when the same axis improves against current in BOTH readings.
            partial = (index["features"][n].get("recover") == axis
                       and result["best"] == "worse" and prior == key["candidate"]
                       and result["current"] == "better")
            need(partial or result["best"] in ("equal", "better"), "HOLD_BEST_" + axis)
        else:
            need(result["best"] == "na" and text(key["reasons"][n]), "BEST_REASON")
        if axis.startswith("target_") and prior != "tie" and result["current"] == "better":
            improved = True
            if n == 0 and axis == required:
                recovered = True
    need(required is None or recovered, "HOLD_PRIMARY_RECOVERY")
    need(improved, "HOLD_NO_VISIBLE_GAIN")
