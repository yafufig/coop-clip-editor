"""Compare true and blank storyboard responses on exactly the same labelled test windows."""
import json
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1]
def index(path):
    rows=[json.loads(s) for s in (ROOT/path).read_text().splitlines() if s.strip()]
    return {r['window_id']:r for r in rows}
def paired(visual,neutral):
    refs={k:r for k,r in index("data/references.jsonl").items() if r['split']=='test'}
    groups=[index(visual),index(neutral)]
    if not all(refs.keys()<=g.keys() for g in groups):
        raise ValueError("Both runs must cover all labelled test windows")
    result={"paired_windows":len(refs),"changed_verdict":sum(groups[0][k]['verdict']!=groups[1][k]['verdict'] for k in refs)}
    for label,group in zip(('real','neutral'),groups):
        result[label]={"invalid":sum(group[k]['invalid'] for k in refs),
                       "correct":sum(not group[k]['invalid'] and group[k]['verdict']==refs[k]['verdict'] for k in refs),
                       "ready":sum(not group[k]['invalid'] and group[k]['verdict']=='ready' for k in refs)}
    return result
if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("actual")
    parser.add_argument("neutral")
    args=parser.parse_args()
    print(json.dumps(paired(args.actual,args.neutral),indent=2))
