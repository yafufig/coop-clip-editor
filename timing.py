"""Paired timestamp ablation on the development split. No editorial scores are inferred."""
import argparse
import json
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
def read(path):
    return [json.loads(s) for s in path.read_text().splitlines() if s.strip()]

def report(seconds, tokens):
    windows = {w["window_id"] for w in read(ROOT/"data/windows.jsonl") if w.get("split") in ("dev","validation")}
    refs = {r["window_id"]:r for r in read(ROOT/"data/pilot_labels.jsonl") if r["window_id"] in windows}
    runs = [[r for r in read(path) if r["window_id"] in refs] for path in (seconds,tokens)]
    if not refs or any({r["window_id"] for r in run} != set(refs) or len(run)!=len(refs) for run in runs):
        raise ValueError("Both runs must cover every labelled dev window exactly once")
    predicted_positive = [{r["window_id"] for r in run if r["verdict"]=="ready" and not r["invalid"]} for run in runs]
    common = predicted_positive[0] & predicted_positive[1] & {k for k,v in refs.items() if v["verdict"]=="ready"}
    result = {"split":"dev","windows":len(refs),"paired_correct_positive_support":len(common)}
    for name,run in zip(("seconds","tokens"),runs):
        errors=[abs(r[k]-refs[r["window_id"]][k]) for r in run if r["window_id"] in common for k in ("start_ms","end_ms")]
        result[name]={"invalid":sum(r["invalid"] for r in run),"correct_verdict":sum(
            not r["invalid"] and r["verdict"]==refs[r["window_id"]]["verdict"] for r in run),
            "mean_boundary_error_seconds_on_paired_positives":mean(errors)/1000 if errors else None}
    return result
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("seconds",type=Path)
    p.add_argument("tokens",type=Path)
    args=p.parse_args()
    print(json.dumps(report(args.seconds,args.tokens),indent=2))
