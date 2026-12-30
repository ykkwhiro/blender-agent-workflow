"""Private, read-only measurements on a host-confirmed review. No launch or verdict."""
import argparse
import io
import json
import math
import re
import sys
from pathlib import Path

from PIL import Image, ImageChops

from . import quality, quality_async
from .api import data, digest, need, sha, unique
from .project import load


def pixels(image):
    path = Path(image["file"])
    need(path.stat().st_size <= 64 * 1024**2, "IMAGE_LIMIT")
    raw = path.read_bytes()
    need(sha(raw) == image["sha256"], "QUALITY_IMAGE_CHANGED")
    with Image.open(io.BytesIO(raw), formats=["PNG"]) as im:
        need(im.width * im.height <= 16_777_216 and im.n_frames == 1
             and im.mode in ("RGB", "RGBA") and raw[24] == 8, "IMAGE_FORMAT")
        im.verify()
    with Image.open(io.BytesIO(raw), formats=["PNG"]) as im:
        im.load()
        return im.convert("RGBA")


def compare(row):
    images = row["images"]
    a, b = (pixels(images[k]) for k in ("basis", "candidate"))
    need(a.size == b.size, "IMAGE_DIMENSIONS")
    # Include alpha and do not lose RGB changes on fully opaque images.
    diff = ImageChops.difference(a, b)
    top = diff.getchannel(0)
    for channel in (1, 2, 3):
        top = ImageChops.lighter(top, diff.getchannel(channel))
    return dict(condition=row["condition"]["name"], size=list(a.size),
                candidate_rgba_sha256=sha(b.tobytes()),
                images={k:v["sha256"] for k,v in images.items()},
                changed_pixels=a.width*a.height-top.histogram()[0],
                max_channel_delta=top.getextrema()[1])


def calibrated(folder, receipt, pin, comparisons):
    from .points import measure_manifest
    import numpy as np
    path = folder/"points.json"
    need(path.resolve() == path and path.is_file() and path.stat().st_size <= 65536, "POINT_MANIFEST")
    raw = path.read_bytes()
    need(sha(raw) == pin, "POINT_MANIFEST_CHANGED")
    m = json.loads(raw, object_pairs_hook=unique)
    need(set(m) == {"calibration", "quality_receipt_sha256", "max_px", "point_count", "frames"}
         and m["calibration"] == "affine_pixels_v1"
         and m["quality_receipt_sha256"] == sha(data(receipt)), "POINT_BINDING")
    limit = m["max_px"]
    need(type(limit) in (int,float) and math.isfinite(limit) and limit >= 0, "POINT_LIMIT")
    need(type(m["point_count"]) is int and 1 <= m["point_count"] <= 100000, "POINT_COUNT")
    rows = receipt["conditions"]
    need(type(m["frames"]) is list and len(m["frames"]) == len(rows), "POINT_COVERAGE")
    need(len({(tuple(c["size"]),c["candidate_rgba_sha256"]) for c in comparisons}) == len(rows),
         "FRAME_REUSED")
    files = [(path,pin)]
    for f,row in zip(m["frames"],rows):
        name = row["condition"]["name"]
        image = row["images"]["candidate"]
        need(set(f) == {"frame","split","image","camera","points","points_sha256"}
             and f["frame"] == name and f["image"] == name+"-candidate.png"
             and f["points"] == name+".csv" and image["capture"].get("camera_type") == "ORTHO",
             "POINT_VIEW")
        need(type(f["camera"]) is list and all(type(v) is list and all(type(x) in (int,float)
             for x in v) for v in f["camera"]), "AFFINE_CAMERA")
        camera = np.asarray(f["camera"])
        need(camera.shape == (2,4) and camera.dtype.kind in "iuf" and np.isfinite(camera).all()
             and np.linalg.matrix_rank(camera[:,:3]) == 2, "AFFINE_CAMERA")
        csv = folder/f["points"]
        need(csv.resolve() == csv and csv.is_file() and csv.stat().st_size <= 16*1024**2
             and digest(csv) == f["points_sha256"], "POINT_FILE_CHANGED")
        files.append((csv,f["points_sha256"]))
    fit = measure_manifest(path,m,image_sizes={c["condition"]:c["size"] for c in comparisons})
    need(all(digest(p) == h and p.resolve() == p for p,h in files), "POINT_FILE_CHANGED")
    scores = fit["scores"]
    need(all(r["n"] == m["point_count"] for r in scores if r["split"] == "check"), "POINT_COVERAGE")
    need(all(math.isfinite(r[k]) for r in scores for k in ("mean_px","p95_px","max_px")), "NONFINITE")
    return dict(manifest_sha256=pin, point_count=m["point_count"], max_px=limit, scores=scores,
                xyz_sha256=sha(data(fit["xyz"])), exceeded=[r["frame"] for r in scores if r["max_px"] > limit])


def review_pin(project, review):
    return sha(data([project.identity, bool(project.cfg.get("quality_async_v1")), review]))


def collect(project, review, review_sha256, calibrated_sha256=None):
    """Host pins the complete review job and, separately, its calibrated observations."""
    need(review_pin(project,review) == review_sha256 and review["role"] == "review"
         and review["allow_edit"] is False and "quality_pending" not in review, "REVIEW_BINDING")
    job = review["job"]
    need(re.fullmatch("[a-f0-9]{32}",job), "QUALITY_JOB")
    base = dict(commit=review["base"], branch=review["base_branch"], model_sha256=review["model_sha256"])
    candidate = review["candidate"]
    receipt = review["quality_receipt"]
    expected = review["quality_receipt_sha256"]
    need(base != candidate and review["branch"] == candidate["branch"]
         and sha(data(receipt)) == expected, "RECEIPT_BINDING")

    def validate():
        if project.cfg.get("quality_async_v1"):
            actual = quality_async.load(project,job,base,candidate)
            need(sha(data(actual)) == expected, "RECEIPT_BINDING")
        else:
            need(quality.check(project,receipt,base,candidate,job) == expected, "RECEIPT_BINDING")

    validate()
    result = dict(project=project.identity, job=job,
                  quality_receipt_sha256=expected, basis_sha256=base["model_sha256"],
                  candidate_sha256=candidate["model_sha256"],
                  comparisons=[compare(row) for row in receipt["conditions"]])
    if calibrated_sha256 is None:
        result.update(state="hold", reason="CALIBRATION_REQUIRED")
    else:
        folder = quality_async.receipt_path(project,job).parent
        points = calibrated(folder,receipt,calibrated_sha256,result["comparisons"])
        result["points"] = points
        if points["exceeded"]:
            result.update(state="hold",reason="POINT_LIMIT_EXCEEDED")
        else:
            result.update(state="inspection_required",reason="NUMERIC_LIMITS_MET")
    validate()
    return result


def report(project, review, review_sha256, calibrated_sha256=None):
    try:
        result = collect(project, review, review_sha256, calibrated_sha256)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, ValueError) else ""
        result = dict(state="hold", reason=reason if re.fullmatch("[A-Z][A-Z0-9_]{1,64}",reason)
                      else "QUALITY_INPUT_UNVERIFIED")
    if isinstance(review_sha256,str) and re.fullmatch("[a-f0-9]{64}",review_sha256):
        result["requested_review_sha256"] = review_sha256
    if isinstance(calibrated_sha256,str) and re.fullmatch("[a-f0-9]{64}",calibrated_sha256):
        result["requested_calibration_sha256"] = calibrated_sha256
    result.update(version=1, run=False, launch=False, max_steps=0, allow_edit=False,
                  handoff=["inspection","research"] if result["state"]=="hold" else ["inspection"])
    return dict(report=result, result_sha256=sha(data(result)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--review-sha256", required=True)
    parser.add_argument("--calibrated-sha256")
    args = parser.parse_args()
    try:
        project = load(args.config)
        raw = sys.stdin.buffer.read(4*1024**2+1)
        need(len(raw) <= 4*1024**2, "REVIEW_SIZE")
        job = json.loads(raw,object_pairs_hook=unique)
    except Exception:
        project,job = None,None
    out = report(project,job,args.review_sha256,args.calibrated_sha256)
    print(data(out).decode())
    return 2 if out["report"]["state"] == "hold" else 0


if __name__ == "__main__":
    raise SystemExit(main())
