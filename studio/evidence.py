"""Private evidence and anonymous export. No network access."""
import secrets
import tempfile
from pathlib import Path
from PIL import Image
from adapters import ADAPTERS
from .api import data, digest, jsonfile, need, save, sha
from . import gate


def assets(root, cfg):
    # Only project-controlled images. No paths in ticket payloads.
    def file(name):
        need(name and Path(name).name == name and name.endswith(".png"), "ASSET_NAME")
        p = root/"assets"/name
        need(not p.is_symlink() and p.is_file(), "MISSING_ASSET")
        return p
    blocked = {sha(gate.public_pixels(file(n)).tobytes()) for n in cfg["private_images"]}
    result = {}
    need(1 <= len(cfg["criteria"]) <= 3, "FEATURE_COUNT")
    for i, item in enumerate(cfg["criteria"]):
        need(set(item)=={"target","neighbor","view","reference","best","reason","recover"}, "CRITERIA")
        for key in ("target","neighbor","view","reason"):
            gate.text(item[key])
        need(item["target"]!=item["neighbor"],"NEIGHBOR")
        need(item["recover"] is None or
             (i==0 and item["best"] and item["recover"] in ("target_shape","target_appearance")),
             "RECOVERY_AXIS")
        for k in ("reference","best"):
            if k=="best" and item[k] is None:
                continue
            img = gate.public_pixels(file(item[k]))
            need(sha(img.tobytes()) not in blocked, "PRIVATE_IMAGE")
            result[f"{k}-{i}.png"] = img
    return result


def hashes(images):
    return {name:sha(data([*img.size,img.mode])+img.tobytes()) for name,img in images.items()}


def render(cfg, model):
    adapter = ADAPTERS[cfg["adapter"]]
    result = {}
    for i, view in enumerate(cfg["views"]):
        for clay in (False, True):
            image = adapter.render(dict(model),view,clay).convert("RGB")
            # Do not transfer metadata.
            key = f"v{i}-{'shape' if clay else 'look'}.png"
            result[key] = Image.frombytes("RGB",image.size,image.tobytes())
    return result


def manifest(folder):
    files = {}
    for p in folder.iterdir():
        need(p.is_file() and not p.is_symlink(), "UNEXPECTED_FILE")
        files[p.name] = digest(p)
    return files


def gallery(root, cfg, model):
    """Immutable galleries. The database selects the current one."""
    images = render(cfg,model)
    path = Path(tempfile.mkdtemp(dir=root/"galleries"))
    for name,img in images.items():
        img.save(path/name)
    save(path/"model.json",model)
    return dict(directory=str(path.relative_to(root)),files=manifest(path),rgb=hashes(images))


def verify_gallery(root,g):
    need(manifest(root/g["gallery"]["directory"])==g["gallery"]["files"], "GALLERY_CHANGED")


def stage(root, g, r, cfg):
    private = Path(tempfile.mkdtemp(dir=root/"reviews"))
    blind = private/"blind"
    blind.mkdir()
    pick = secrets.choice("AB")
    images = assets(root,cfg)
    need(hashes(images)==g["assets"], "ASSETS_CHANGED")
    for name,img in images.items():
        img.save(blind/name)
    old = render(cfg,g["model"])
    new = render(cfg,g["model"] | r["patch"])
    need(hashes(old)==g["gallery"]["rgb"], "BASE_RENDER_CHANGED")
    need(hashes(old)!=hashes(new),"NO_VISIBLE_CHANGE")
    for label in "AB":
        for key,img in (new if label==pick else old).items():
            img.save(blind/(label+"-"+key))
    features = []
    for i,item in enumerate(cfg["criteria"]):
        feature = {k:item[k] for k in ("target","neighbor","view","recover")}
        for k in ("reference","best"):
            if item[k] is not None:
                feature[k] = f"{k}-{i}.png"
        features.append(feature)
    index = dict(features=features,images=manifest(blind),nonce=secrets.token_hex(16),
                 views=[v["label"] for v in cfg["views"]])
    save(blind/"index.json",index)
    for name in index["images"] | {"index.json":None}:
        import os
        os.utime(blind/name,(946684800,946684800))
    key = dict(candidate=pick,reasons=[i["reason"] for i in cfg["criteria"]])
    comparison = dict(index=sha(data(index)),key=sha(data(key)),count=len(features),
                      required_axis=features[0]["recover"])
    claim = dict(base=g["tip"],ticket=r["id"],grant=r["grant"],patch=r["patch"],
                 rgb=hashes(new),comparison=comparison,files=manifest(blind))
    r["review"] = dict(id=sha(data(claim)),claim=claim,key=key,blind=str(blind.relative_to(root)))
    return dict(stage=r["review"]["id"],blind=str(blind),index=comparison["index"])


def check(root, g, r, cfg, stage_id):
    v = r["review"]
    c = v["claim"]
    need(v["id"]==stage_id==sha(data(c)), "WRONG_STAGE")
    need(c["base"]==g["tip"] and c["ticket"]==r["id"] and c["grant"]==r["grant"]
         and c["patch"]==r["patch"], "STALE_STAGE")
    folder = root/v["blind"]
    need(c["files"]==manifest(folder) and hashes(assets(root,cfg))==g["assets"], "EVIDENCE_CHANGED")
    return jsonfile(folder/"index.json")


def inspect(folder, expected):
    index = jsonfile(folder/"index.json")
    need(sha(data(index))==expected, "WRONG_INDEX")
    images = manifest(folder)
    images.pop("index.json")
    need(images==index["images"], "EVIDENCE_CHANGED")
    return dict(views=index["views"],features=index["features"],template=gate.template(index,expected))
