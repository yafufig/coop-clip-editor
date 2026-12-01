"""Measure structural preservation against the locked, source-derived pilot labels."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path


def load(path):
    if path.suffix==".csv":
        import csv
        csv.field_size_limit(32_000_000)
        with path.open() as f:
            return list(csv.DictReader(f))
    return [json.loads(s) for s in path.read_text().splitlines() if s.strip()]


def answer(v):
    if isinstance(v,dict):
        return v
    try:
        obj=json.loads(v)
        return obj if isinstance(obj,dict) else {}
    except (TypeError,ValueError):
        return {}


def valid(d, duration):
    a,p,b = (d.get(k) for k in ("start_ms","payoff_ms","end_ms"))
    if not all(k in d for k in ("start_ms","payoff_ms","end_ms","verdict","reason","score")):
        return False
    s=d["score"]
    if isinstance(s,bool) or not isinstance(s,(int,float)) or not math.isfinite(s) or not 0<=s<=1:
        return False
    if d["verdict"]=="reject":
        return a is None and p is None and b is None
    return d["verdict"]=="ready" and all(type(x) is int for x in (a,p,b)) and 0<=a<=p<b<=duration and 15000<=b-a<=30000


def compare(src,other,windows,field):
    grouped = {}
    for r in other:
        wid = r.get("window_id")
        if wid in grouped:
            raise ValueError(f"duplicate window_id {wid}")
        grouped[wid]=r
    c=Counter()
    for r in src:
        wid=r["window_id"]
        orig=answer(r["completion"])
        row=grouped.get(wid,{})
        candidate=answer(row.get(field))
        c["matched"]+=bool(row)
        c["original_schema_valid"]+=valid(orig,windows[wid])
        c["candidate_schema_valid"]+=valid(candidate,windows[wid])
        c["same_verdict"]+=bool(candidate) and orig.get("verdict")==candidate.get("verdict")
        c["unchanged_image_bytes"]+=bool(row.get("image")) and row["image"]==r["image"]
        if orig.get("verdict")=="ready":
            c["source_positives"]+=1
            if valid(candidate,windows[wid]) and candidate["verdict"]=="ready":
                c["preserved_scripted_payoff"]+=candidate["start_ms"]<=orig["payoff_ms"]<candidate["end_ms"]
    return dict(total=len(src),export_rows=len(other),**c)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("original",type=Path)
    p.add_argument("export",type=Path)
    p.add_argument("--field",default="enhanced_completion")
    p.add_argument("--windows",type=Path,default=Path(__file__).resolve().parents[1]/"data/windows.jsonl")
    args=p.parse_args()
    w={r["window_id"]:r["end_ms"]-r["start_ms"] for r in load(args.windows)}
    print(json.dumps(compare(load(args.original),load(args.export),w,args.field),indent=2))
