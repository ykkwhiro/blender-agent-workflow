"""Conservative explicit Issue-reference extraction for scoped research.

Extraction is not semantic inference. Any issue-like token that cannot be
mapped to the same project and an unambiguous positive numeric Issue ID
raises, so the caller retains the strict full comparison rule.
"""
from collections.abc import Mapping
import json
import re
from urllib.parse import urlsplit, unquote
from unicodedata import normalize, category


class AmbiguousIssueReference(ValueError):
    pass


POSITIVE=re.compile(r"[1-9][0-9]*\Z")
URL=re.compile(r"""(?:(?:https?|ftp)://[^\s<>"'`]+|(?<![A-Za-z0-9_.-])(?:www\.)?(?:api\.)?github\.com/[^\s<>"'`]+)""",re.I)
CROSS=re.compile(r"(?<![A-Za-z0-9_./-])([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\s*#\s*([+-]?[0-9]+)(?![A-Za-z0-9_/-]|\.[0-9])")
HASH=re.compile(r"#\s*[+-]?[0-9]+")
ISSUE_TERMS=r"(?:issues?|pulls?|tickets?|tasks?|bugs?|work[-_ ]?items?|trackers?)"
# Unknown bare key-like IDs are ambiguous. This deliberately favors strict
# comparison over guessing that another prefix is unrelated.
KEY_LIKE=re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9_]{0,63}[-_:][A-Za-z0-9_]*[0-9][A-Za-z0-9_]*(?![A-Za-z0-9_-]|\.[A-Za-z0-9])")
# Common production labels that also match the generic unknown-key grammar.
# Explicit Issue syntax and the configured project prefix take precedence.
# Keep the vocabulary narrow. In particular, arbitrary PREFIX-123 is not
# evidence of a file, frame or coordinate.
PRODUCTION_LABEL=re.compile(
    r"(?:(?P<axis>[xyzXYZ])[0-9]+-(?P=axis)?[0-9]+(?:px|mm|cm|m|deg)?"
    r"|[xyzXYZ]:[0-9]+(?:px|mm|cm|m|deg)?"
    r"|[fF][0-9]+-[fF]?[0-9]+"
    r"|(?:IMG|FRAME|IMAGE|RENDER|VIEW)_[0-9]+"
    r"|(?:[fF]rames?|[iI]mg|[iI]mage|[sS]heet|[vV]iew|[rR]ender)[-_:][0-9]+"
    r"|[rR]ef[-_](?:sheet|image|img|view|frame)_?[0-9]+)"
)
# URL slugs such as paper-2024 and reference-v2 are ordinary asset paths.
# Treat only an exact uppercase ticket-like segment (or explicit Issue path/
# query context) as ambiguous in an otherwise external document URL.
URL_KEY_LIKE=re.compile(r"(?:^|[/=&#?])[A-Z][A-Z0-9_]{0,63}-[A-Z0-9]*[0-9][A-Z0-9]*(?=$|[/&#?])")
ISSUE_LIKE=re.compile(r"(?i)(?:\b"+ISSUE_TERMS+
    r"(?:[_ -]?(?:number|no\.?|id|ref|key))?\s*[-/#:=：]?\s*(?:[0-9]|[A-Za-z][A-Za-z0-9_.:-]*[0-9])"
    r"|(?:チケット|課題|イシュー)(?:番号|ID)?\s*[#:=：]?\s*(?:[0-9]|[A-Za-z][A-Za-z0-9_.:-]*[0-9]))")
ISSUE_PATH=re.compile(r"(?i)(?:/"+ISSUE_TERMS+r"(?:/|$|[?#])|/(?:jira|youtrack|redmine|bugzilla|workitems)(?:/|$|[?#])|/browse/[A-Za-z][A-Za-z0-9_]*-[0-9]+(?:/|$|[?#])|#[0-9]+)")
DASHES=str.maketrans({c:"-" for c in "‐‑‒–—―−"})



def id_number(value):
    if not isinstance(value,str) or not POSITIVE.fullmatch(value):
        raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_NUMBER")
    return value


def _issue_like_url(value,prefix):
    return bool(ISSUE_PATH.search(value) or URL_KEY_LIKE.search(value)
                or re.search(re.escape(prefix)+r"[0-9]",value,re.I) or ISSUE_LIKE.search(value))


def _url_reference(project,raw):
    # Remove surrounding prose punctuation only; preserve a URL's internal
    # fragment/query. Canonical GitHub issue links may have a comment anchor.
    raw=raw.rstrip(".,;:!?)]}、。）」』】")
    value=raw if "://" in raw else "https://"+raw
    try:u=urlsplit(value)
    except ValueError as exc:raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_URL") from exc
    path=unquote(u.path)
    host=(u.hostname or "").lower()
    if host in ("gh.io","git.io"):raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_SHORTLINK")
    issue_like=_issue_like_url(path+("#"+u.fragment if u.fragment else "")+
                               ("?"+unquote(u.query) if u.query else ""),project.ticket_prefix)
    if host not in ("github.com","api.github.com"):
        if issue_like:raise AmbiguousIssueReference("EXTERNAL_OR_AMBIGUOUS_ISSUE_URL")
        return None
    if not issue_like:return None
    try:port=u.port
    except ValueError as exc:raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_URL") from exc
    if u.scheme!="https" or u.username is not None or u.password is not None or port not in (None,443):
        raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_URL")
    # A percent-encoded delimiter may hide other paths. Parse only literal
    # canonical path forms; otherwise require strict comparison.
    if path!=u.path or "//" in path:raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_URL")
    pattern=(r"/repos/([^/]+/[^/]+)/issues/([^/]+)/?" if host=="api.github.com"
             else r"/([^/]+/[^/]+)/issues/([^/]+)/?")
    m=re.fullmatch(pattern,path,re.I)
    if not m or m.group(1).casefold()!=project.repository.casefold():
        raise AmbiguousIssueReference("FOREIGN_OR_UNKNOWN_ISSUE_URL")
    # Only known issue comment/section fragments are harmless. A numeric or
    # other issue-like fragment could be a second ticket reference.
    if u.fragment and not re.fullmatch(r"(?:issuecomment|event|discussion_r|issue)-[0-9]+",u.fragment):
        raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_FRAGMENT")
    if u.query and _issue_like_url(unquote(u.query),project.ticket_prefix):
        raise AmbiguousIssueReference("AMBIGUOUS_ISSUE_QUERY")
    return id_number(m.group(2))


# Explicit structured reference fields across common snake/camel/kebab
# spellings. Any other field carrying an Issue/ticket identifier-like
# meaning is ambiguous, not silently skipped. Descriptive fields are
# walked as ordinary text, not interpreted as numeric identities.
NUMBER_FIELDS={"issue","issue_number","ticket","ticket_number","duplicate_of",
               "issues","tickets","issue_numbers","ticket_numbers"}
ID_FIELDS={"issue_id","ticket_id","issue_ids","ticket_ids"}
DESCRIPTIVE_SUFFIX={"title","titles","body","description","problem","state","status",
                    "priority","label","labels","comment","comments","count","total"}
AMBIGUOUS_NUMERIC_FIELDS={"related","target","canonical","dependency","dependencies","depends_on",
                          "parents","children","linked","references","refs"}
QUALIFIERS=r"(?:related|target|canonical|source|parent|child|linked|duplicate|dependent|dependency|referenced|previous|prior|affected|blocked_by|blocks|resolved|existing|seen|consulted|other|same|selected)"


def field_name(value):
    value=normalize("NFKC",str(value))
    if any(k in value for k in ("チケット","課題","イシュー")):
        if any(k in value for k in ("外部","別リポジトリ","他リポジトリ")):return "foreign_issue"
        if "ID" in value.upper():return "issue_id"
        if "番号" in value:return "issue_number"
        if any(k in value for k in ("タイトル","本文","説明","件数","状態","コメント")):return "issue_description"
        return "issues"
    return re.sub(r"[^a-z0-9]+","_",re.sub(r"([a-z0-9])([A-Z])",r"\1_\2",value).casefold()).strip("_")


def ref_field(name):
    name=field_name(name)
    # Support compact key spellings used by existing adapters.
    compact=name.replace("_","")
    aliases={"issuenumber":"issue_number","ticketnumber":"ticket_number","issueid":"issue_id",
             "ticketid":"ticket_id","relatedissues":"related_issues","relatedtickets":"related_tickets",
             "relatedissueids":"related_issue_ids","relatedticketids":"related_ticket_ids",
             "relatedissuenumbers":"related_issue_numbers","relatedticketnumbers":"related_ticket_numbers"}
    name=aliases.get(compact,name)
    if ("foreign" in name or "external" in name or "cross_repo" in name or "other_repo" in name) and ("issue" in name or "ticket" in name):
        return "ambiguous"
    if name in NUMBER_FIELDS:return "number"
    if name in ID_FIELDS:return "id"
    m=re.fullmatch(r"(?:"+QUALIFIERS+r"_)*(?:issues?|tickets?)(?:_(number|numbers|id|ids|key|keys|ref|refs|reference|references|url|urls|link|links))?",name)
    if m:
        return "id" if m.group(1) in ("id","ids","key","keys") else "number"
    # Plural qualifier after noun (issue_related / ticket_dependencies)
    # is not a known reference schema; reject unless purely descriptive.
    parts=name.split("_")
    if ("issue" in compact or "ticket" in compact):
        if parts[-1] in DESCRIPTIVE_SUFFIX:return "description"
        return "ambiguous"
    if any(k in ("task","tasks","bug","bugs","workitem","workitems","tracker","trackers","pullrequest","pullrequests") for k in parts):
        return "ambiguous"
    return None


def _fields(value):
    fields={}
    for k,v in value.items():
        name=field_name(k)
        if name in fields:raise AmbiguousIssueReference("AMBIGUOUS_STRUCTURED_FIELD")
        fields[name]=v
    return fields



def _repo_check(fields,project):
    for repo_field in ("repository","repo","repo_full_name","repository_full_name","github_repository"):
        if repo_field in fields and (not isinstance(fields[repo_field],str)
           or fields[repo_field].casefold()!=project.repository.casefold()):
            raise AmbiguousIssueReference("FOREIGN_OR_AMBIGUOUS_STRUCTURED_REPOSITORY")


def _structured_ref(value,project,depth,*,numeric=True):
    if depth>12:raise AmbiguousIssueReference("NESTED_ISSUE_REFERENCE")
    if value is None:return
    if type(value) is int or isinstance(value,str) and re.fullmatch(r"[+-]?[0-9]+",value.strip()):
        if not numeric:raise AmbiguousIssueReference("AMBIGUOUS_STRUCTURED_ISSUE_ID")
        yield "#"+id_number(str(value).strip())
    elif isinstance(value,(list,tuple)):
        for v in value:yield from _structured_ref(v,project,depth+1,numeric=numeric)
    elif isinstance(value,Mapping):
        fields=_fields(value)
        _repo_check(fields,project)
        refs={k:ref_field(k) for k in fields}
        if "ambiguous" in refs.values():raise AmbiguousIssueReference("AMBIGUOUS_STRUCTURED_ISSUE_FIELD")
        keys={k for k,v in refs.items() if v in ("number","id")}|(set(fields)&{"number","url","html_url"})
        if not keys:raise AmbiguousIssueReference("AMBIGUOUS_STRUCTURED_ISSUE_ID")
        for k in keys:
            yield from _structured_ref(fields[k],project,depth+1,numeric=refs[k]!="id")
    elif isinstance(value,str):
        # An explicitly named Issue field can contain a same-repo link or
        # formal ID. An unparseable field cannot be declared unrelated.
        if not _extract_text(project,value):raise AmbiguousIssueReference("AMBIGUOUS_STRUCTURED_ISSUE_ID")
        yield value
    else:raise AmbiguousIssueReference("AMBIGUOUS_STRUCTURED_ISSUE_ID")


def _strings(value,project,depth=0):
    if depth>12:raise AmbiguousIssueReference("NESTED_ISSUE_REFERENCE")
    if isinstance(value,str):
        s=value.strip()
        # A JSON string/object/array may itself contain another encoded
        # structured value. Walk strings and keys, not serialized escape
        # sequences. Plain prose is scanned directly.
        if s.startswith(("{","[",chr(34))):
            def unique(pairs):
                result={}
                for k,v in pairs:
                    if k in result:raise AmbiguousIssueReference("DUPLICATE_STRUCTURED_ISSUE_KEY")
                    result[k]=v
                return result
            try:decoded=json.loads(s,object_pairs_hook=unique)
            except AmbiguousIssueReference:raise
            except (ValueError,TypeError):decoded=None
            if isinstance(decoded,(str,list,dict)) and decoded!=value:
                yield from _strings(decoded,project,depth+1);return
        if re.search(r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|/)",s):
            # Unparsed escaped reference delimiters embedded in prose
            # cannot be safely attributed without a parser for that format.
            raise AmbiguousIssueReference("AMBIGUOUS_ESCAPED_ISSUE_REFERENCE")
        yield value
    elif isinstance(value,Mapping):
        fields=_fields(value)
        _repo_check(fields,project)
        for k,v in fields.items():
            kind=ref_field(k)
            if kind=="ambiguous" and v not in (None,"",[],{}):
                raise AmbiguousIssueReference("AMBIGUOUS_STRUCTURED_ISSUE_FIELD")
            if kind in ("number","id"):
                yield from _structured_ref(v,project,depth+1,numeric=kind!="id")
            if k in AMBIGUOUS_NUMERIC_FIELDS:
                candidates=v if isinstance(v,(list,tuple)) else [v]
                if any(type(item) is int or isinstance(item,str) and re.fullmatch(r"[+-]?[0-9]+",item.strip())
                       or isinstance(item,Mapping) and (any(field_name(k) in ("number","id","repo","repository") for k in item)
                           or any(str(k).isdecimal() for k in item)) for item in candidates):
                    raise AmbiguousIssueReference("AMBIGUOUS_NUMERIC_DEPENDENCY_FIELD")
        for k,v in value.items():
            yield from _strings(k,project,depth+1);yield from _strings(v,project,depth+1)
    elif isinstance(value,(list,tuple)):
        for v in value:yield from _strings(v,project,depth+1)


def _extract_text(project,value):
    # NFKC makes full-width hash and digits explicit references (not silent
    # misses). Confusing forms still fail positive-integer parsing.
    source="".join(c for c in normalize("NFKC",value).translate(DASHES) if category(c)!="Cf")
    decoded=unquote(source)
    if decoded!=source and _issue_like_url(decoded,project.ticket_prefix):
        raise AmbiguousIssueReference("AMBIGUOUS_ENCODED_ISSUE_REFERENCE")
    # An explicit repository qualifier in prose/embedded JSON may shift
    # the meaning of otherwise local-looking formal IDs. Do not guess.
    for qualifier in re.finditer(r"""(?i)(?:\brepo(?:sitory)?\b|["']repo_full_name["'])\s*["']?\s*[:=]?\s*["']?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)""",source):
        if qualifier.group(1).casefold()!=project.repository.casefold():
            raise AmbiguousIssueReference("FOREIGN_ISSUE_REPOSITORY_QUALIFIER")
    ids=set();spans=[]
    def mask(text,intervals):
        chars=list(text)
        for start,end in intervals:chars[start:end]=" "*(end-start)
        return "".join(chars)
    for m in URL.finditer(source):
        n=_url_reference(project,m.group())
        if n is not None:ids.add(n)
        spans.append(m.span())
    rest=mask(source,spans)
    spans=[]
    for m in CROSS.finditer(rest):
        if m.group(1).casefold()!=project.repository.casefold():
            raise AmbiguousIssueReference("FOREIGN_ISSUE_REFERENCE")
        # Spaced owner/repo #n has explicit repo identity and is safe.
        ids.add(id_number(m.group(2)));spans.append(m.span())
    rest=mask(rest,spans)
    # Prefix may contain punctuation and must be escaped as config data.
    ticket=re.compile(r"(?i)(?<![A-Za-z0-9_.-])"+re.escape(project.ticket_prefix)+r"([+-]?[0-9]+)(?![A-Za-z0-9_/-]|\.[0-9])")
    spans=[]
    for m in ticket.finditer(rest):
        ids.add(id_number(m.group(1)));spans.append(m.span())
    rest=mask(rest,spans)
    # A malformed formal-ID candidate is ambiguous, not unrelated.
    if re.search(re.escape(project.ticket_prefix)+r"\s*[+-]?[0-9]",rest,re.I):
        raise AmbiguousIssueReference("AMBIGUOUS_FORMAL_TICKET_ID")
    spans=[]
    for m in HASH.finditer(rest):
        start,end=m.span()
        # Qualified or malformed fragments that the cross/URL parser did
        # not consume are not local plain #n. Avoid partial numeric matches.
        prev=rest[start-1:start];nxt=rest[end:end+1]
        if (prev and re.match(r"[A-Za-z0-9_/#.-]",prev) or
            nxt and re.match(r"[A-Za-z0-9_/-]",nxt) or
            re.match(r"\.[0-9]",rest[end:end+2])):
            raise AmbiguousIssueReference("AMBIGUOUS_HASH_ISSUE_REFERENCE")
        token=m.group()[1:]
        if not token.isdecimal():raise AmbiguousIssueReference("AMBIGUOUS_HASH_ISSUE_REFERENCE")
        ids.add(id_number(token));spans.append(m.span())
    rest=mask(rest,spans)
    # Embedded non-JSON key/value fragments with reference-shaped fields
    # are not safely attributable, even if their value is an array/object.
    for field in re.finditer(r"""["']([A-Za-z0-9_.-]+)["']\s*:""",rest):
        if ref_field(field.group(1)) not in (None,"description"):
            raise AmbiguousIssueReference("AMBIGUOUS_EMBEDDED_STRUCTURED_ISSUE_REFERENCE")
    if (ISSUE_LIKE.search(rest) or ISSUE_PATH.search(rest)
        or any(not PRODUCTION_LABEL.fullmatch(m.group()) for m in KEY_LIKE.finditer(rest))
        or re.search(r"\b(?:ticket|issue|Ticket|Issue)\s+[A-Z][A-Z0-9_]*-[A-Z0-9_]+",rest)
        or re.search(r"(?:チケット|課題|イシュー)\s+[^\W\d_]+[-_:][0-9]+",rest)):
        raise AmbiguousIssueReference("UNPARSED_ISSUE_REFERENCE")
    return ids


def extract(project,*values,known=None):
    result=set()
    for value in values:
        for s in _strings(value,project):
            result.update(_extract_text(project,s))
    if known is not None and result-set(known):
        raise AmbiguousIssueReference("UNKNOWN_ISSUE_REFERENCE")
    return result
