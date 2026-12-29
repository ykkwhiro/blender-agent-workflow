"""Compact immutable index selectors for existing fixed-length data sets."""
def indices(selector,limit=None):
    if type(selector)==list:
        out=selector
    elif type(selector)==dict and set(selector)=={"start","stop","stride","exclude"}:
        a,b,s,exclude=(selector[k] for k in ("start","stop","stride","exclude"))
        if not (type(a)==type(b)==type(s)==int and 0<=a<b<=10000000 and s>0
                and type(exclude)==list and all(type(i)==int and 0<=i<s for i in exclude)):
            raise ValueError("DELTA_INDEX_SELECTOR")
        no=set(exclude);out=[i for i in range(a,b) if i%s not in no]
    else:raise ValueError("DELTA_INDEX_SELECTOR")
    if not (out and all(type(i)==int and i>=0 and (limit is None or i<limit) for i in out) and len(set(out))==len(out)):
        raise ValueError("DELTA_INDICES")
    return out
