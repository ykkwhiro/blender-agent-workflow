"""Read links from the ticket. Never write a second source list or fetch a URL."""
from pathlib import Path
import re
from urllib.parse import urlsplit

from .api import data, digest, need, sha
from .inspection_inputs import DIRECTORY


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


def source(title, body, notes, previous):
    """Only change bullet presentation on standalone reference link lines."""
    def format_links(text, bullet):
        # Replace just the value spans. Header text and all non-link bytes stay exact.
        matches = list(_HEADER.finditer(text))
        for i in reversed(range(len(matches))):
            m = matches[i]
            if m[1] not in ("参照","リファレンス","必要資料"):
                continue
            end = matches[i+1].start() if i+1<len(matches) else len(text)
            def style(line):
                v = line[2].removeprefix("- ")
                return line[1]+bullet+v if _LINK.fullmatch(v) else line[0]
            block = re.sub(r"(?m)^([ \t]*)([^\r\n]+)",style,text[m.end():end])
            text = text[:m.end()]+block+text[end:]
        return text
    raw = sha(data([title,body,notes]))
    if previous==raw:
        return raw
    for bullet in ("","- "):
        normalized = sha(data([title,format_links(body,bullet),
                               [format_links(x,bullet) for x in notes]]))
        if not previous or normalized==previous:
            return normalized
    return raw


class TicketIndex(dict):
    """Parse routine work now and archived evidence only on explicit lookup."""
    def __init__(self,q,discover):
        self.issues,self.rows,self.project = q.issues,q.rows,q.project
        self.discover = discover
        self.sources = dict(q.board.get("research_sources_v1",{}))
        for n in self.issues:
            if n not in q.archived:
                self[n]

    def __missing__(self,n):
        d = self.discover(self.issues[n],self.project,self.rows.get(n,{}).get("source"))
        ticket,old = d.get("ticket"),self.sources.get(n)
        if ticket and not (old and not ticket["acceptance"] and not ticket["comparison_area"]
                and ticket["links"]==sorted(a["path"] for a in old["assets"])
                and ticket["references"]==old["references"]):
            self.sources[n] = ticket
        self[n] = d
        return d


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


def resolve(q,n):
    """Called for selected evidence only. No I/O when ranking unrelated tickets."""
    spec = q.sources.get(n)
    if not spec or "links" not in spec:
        return spec
    assets = []
    need(n not in spec["references"], "SELF_REFERENCE")
    need(len(spec["links"])<=64 and (spec["links"] or spec["references"]), "LINK_REQUIRED")
    for link in spec["links"]:
        try:
            path = local_path(link)
            assets.append(dict(kind="reference",path=path,sha256=digest(file(q,path))))
        except (OSError,RuntimeError,ValueError) as exc:
            raise ValueError("MISSING_REFERENCE #"+n+" "+link[:200]) from exc
    return dict(spec,assets=assets)
