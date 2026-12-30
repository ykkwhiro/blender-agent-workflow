"""Calibrated affine cameras only. No landmark inference or camera calibration."""
import csv
from pathlib import Path
import numpy as np
from .api import jsonfile, need, digest


def measure(path):
    return measure_manifest(Path(path), jsonfile(path))


def measure_manifest(path, manifest, *, image_sizes=None):
    """Evaluate a manifest already read by the controller."""
    groups = {"fit": [], "check": []}
    seen = set()
    n=manifest.get("point_count")
    need(type(n) is int and 1<=n<=1000000,"POINT_COUNT")
    for f in manifest["frames"]:
        group = f["split"]
        need(group in groups, "SPLIT")
        file = path.parent / f["points"]
        # Reuse of a source frame or annotation in both splits is invalid.
        keys = {("frame", f["frame"]), ("image", digest(path.parent/f["image"])),
                ("points", digest(file))}
        need(not seen & keys, "FRAME_REUSED")
        seen.update(keys)
        camera = np.asarray(f["camera"], dtype=float)
        need(camera.shape == (2,4) and np.isfinite(camera).all(), "AFFINE_CAMERA")
        with file.open(encoding="utf-8-sig", newline="") as inp:
            rows = sorted(csv.DictReader(inp), key=lambda r:int(r["id"]))
        need([int(r["id"]) for r in rows] == list(range(n)), "POINT_IDS")
        need(all(r["visible"] in ("0","1") for r in rows), "VISIBILITY")
        obs = np.array([[float(r["x"]),float(r["y"])] for r in rows])
        need(np.isfinite(obs).all(), "NONFINITE")
        mask = np.array([r["visible"]=="1" for r in rows])
        need(mask.any(), "EMPTY_FRAME")
        if image_sizes is not None:
            need((obs[mask] >= 0).all() and (obs[mask] < image_sizes[f["frame"]]).all(), "POINT_OUTSIDE_IMAGE")
        groups[group].append((f["frame"], camera, obs, mask))
    need(len(groups["fit"])>=2 and groups["check"], "NEED_FIT_AND_CHECK")
    xyz = []
    for i in range(n):
        visible = [(m,p[i]) for _,m,p,mask in groups["fit"] if mask[i]]
        need(len(visible)>=2, f"INSUFFICIENT_FIT_{i}")
        A = np.vstack([m[:,:3] for m,_ in visible])
        b = np.concatenate([v-m[:,3] for m,v in visible])
        x, _, rank, singular = np.linalg.lstsq(A,b,rcond=None)
        need(rank==3, f"DEGENERATE_CAMERA_{i}")
        xyz.append(x)
    points = np.asarray(xyz)
    scores = []
    for split, frames in groups.items():
        for frame,m,p,mask in frames:
            diff = points[mask] @ m[:,:3].T + m[:,3] - p[mask]
            err = np.linalg.norm(diff,axis=1)
            scores.append(dict(frame=frame,split=split,n=len(err),mean_px=float(err.mean()),
                               p95_px=float(np.percentile(err,95)),max_px=float(err.max())))
    return dict(xyz=points.tolist(),scores=scores)
