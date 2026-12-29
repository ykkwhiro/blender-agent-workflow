import csv, json, subprocess, sys, tempfile
from pathlib import Path
from PIL import Image
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
def measure(error=None):
    file=d/"frames.json"
    file.write_text(json.dumps(dict(point_count=16,frames=frames)))
    result=subprocess.run([sys.executable,"-m","studio","points",str(file)],cwd=ROOT,
                          capture_output=True,text=True)
    if error:
        assert result.returncode==2 and error in result.stderr,result.stderr
    else:
        assert not result.returncode,result.stderr
        return json.loads(result.stdout)

def write(i,dx=0,n=16):
    p=xyz[:n]@np.array(cameras[i])[:,:3].T+[dx,0]
    with (d/f"{i}.csv").open("w",newline="") as f:
        w=csv.writer(f)
        w.writerow(["id","x","y","visible"])
        for j,(x,y) in enumerate(p):
            w.writerow([j,x,y,1])

with tempfile.TemporaryDirectory() as work:
    d=Path(work)
    xyz=np.array([[i%4,i//4,i%11] for i in range(16)])
    cameras=[[[1,0,0,0],[0,1,0,0]],[[0,0,1,0],[0,1,0,0]],[[1,0,1,0],[0,1,0,0]]]
    frames=[]
    for i,c in enumerate(cameras):
        Image.new("RGB",(64,64),(i,0,0)).save(d/f"{i}.png")
        write(i)
        frames.append(dict(camera=c,points=f"{i}.csv",image=f"{i}.png",frame=str(i),
                           split="fit" if i<2 else "check"))
    a=measure()
    assert np.allclose(xyz,a["xyz"]) and a["scores"][-1]["max_px"]<1e-9
    write(2,dx=4)
    b=measure()
    assert a["xyz"]==b["xyz"] and abs(b["scores"][-1]["mean_px"]-4)<1e-9
    frames[2]["image"]="1.png"
    measure("FRAME_REUSED")
    frames[2]["image"]="2.png"
    write(2,n=15)
    measure("POINT_IDS")
    write(2)
    frames[1]["camera"]=cameras[0]
    measure("DEGENERATE_CAMERA")
    print("PASS 5 CLI calls: 16 fixture xyz, independent +4px, duplicate, missing ID, rank deficiency")
