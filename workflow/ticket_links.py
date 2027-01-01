"""Read links from the ticket. Never write a second source list or fetch a URL."""
from pathlib import Path
import re
from urllib.parse import urlsplit

from studio.api import data, digest, need, sha
DIRECTORY = "inspection-inputs-v1"


_HEADER = re.compile(r"(?m)^(?:##[ \t]*)?(問題点?|リファレンス|参照|必要資料|解決方針|方針|受入条件|部位)(?:[：:]|[ \t]*\r?$)")
_LINK = re.compile(r"https://\S+|[^\s]+\.[a-zA-Z0-9]{1,10}|#[1-9][0-9]{0,18}")


def sections(text):
    parts = _HEADER.split(text)
    names = {"リファレンス":"参照","必要資料":"参照","問題点":"問題","解決方針":"方針"}
    return {names.get(k,k):v.strip() for k,v in zip(parts[1::2],parts[2::2],strict=True)}


def criterion(value):
    value = value.strip() if isinstance(value,str) else ""
    return "" if len(value)>4096 or value.casefold() in ("未定","未確定","要確認","tbd") else value


def acceptance(info, plan=None):
    """A researcher may supply a missing criterion, never replace a ticket's criterion."""
    bound = criterion(info.get("ticket",{}).get("acceptance"))
    proposed = criterion((plan or {}).get("acceptance",bound))
    return proposed if not bound or proposed==bound else ""


def ticket(fields, notes):
    """One effective reference block. An owner correction replaces the whole block."""
    current = dict(fields)
    for note in notes:
        current.update(sections(note))
    lines = [line.strip().removeprefix("- ").strip()
             for line in current.get("参照","").splitlines() if line.strip()]
    explicit = "受入条件" in current or "部位" in current
    if not explicit and not any(_LINK.fullmatch(v) for v in lines):
        return None
    refs, paths = set(), set()
    for value in lines:
        if re.fullmatch(r"#[1-9][0-9]{0,18}",value):
            refs.add(value[1:])
        else:
            paths.add(value)
    fields["参照"] = "\n".join(lines)
    return dict(acceptance=criterion(current.get("受入条件")),links=sorted(paths),
                references=sorted(refs,key=int),comparison_area=current.get("部位",""))


def local_path(link):
    if link.startswith("https://"):
        # Only an authorized, project-local, current URL snapshot is readable.
        u = urlsplit(link)
        need(u.hostname and not u.username and not u.password, "URL_REQUIRED")
        return "url/"+sha(link.encode())
    need(link and len(link)<=256 and all(x not in ("",".","..") for x in link.split("/"))
         and "\\" not in link and ":" not in link and link.isprintable(), "FILE_REQUIRED")
    return link


def file(q, path):
    p = Path(q.project.model["root"])/DIRECTORY/path
    need(p.resolve()==p and p.is_file() and p.stat().st_size>0, "FILE_REQUIRED")
    return p
