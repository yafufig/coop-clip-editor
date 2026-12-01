"""Build the local Russian import, review sheets and playable examples."""
import csv
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RU = ROOT / "field/ru"
SPEECH = ROOT / "field/speech"


def read_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def write_rows(path, records):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records))


def spreadsheet(path, records):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def main():
    references = {s["source_id"]: s for s in json.loads((RU / "sources.json").read_text())}
    sources = {s["source_id"]: s for s in json.loads((SPEECH / "sources.json").read_text())}
    windows = {w["window_id"]: w for w in read_rows(SPEECH / "windows.jsonl")}
    labels = read_rows(SPEECH / "labels/teacher.jsonl")
    if len(labels) != len(windows) or {l["window_id"] for l in labels} != set(windows):
        raise ValueError("Teacher output and input windows do not match")

    originals = read_rows(SPEECH / "labels/original.jsonl")
    for record in originals:
        source_id = record["source_id"]
        record.update(split=sources[source_id]["split"], source_url=references[source_id]["watch_url"],
                      source_license=references[source_id]["recording_license_as_listed"])
    train = [r for r in originals if r["split"] == "train"]
    holdout = [r for r in originals if r["split"] == "external"]
    write_rows(SPEECH / "train.jsonl", train)
    write_rows(SPEECH / "holdout.jsonl", holdout)
    ranked = sorted(train, key=lambda r: hashlib.sha256(r["window_id"].encode()).digest())
    positive = [r for r in ranked if json.loads(r["completion"])["verdict"] == "ready"]
    negative = [r for r in ranked if json.loads(r["completion"])["verdict"] == "reject"]
    pilot_ids = {r["window_id"] for r in positive[:10] + negative[:10]}
    write_rows(SPEECH / "pilot-20.jsonl", [r for r in ranked if r["window_id"] in pilot_ids])

    review, blind, best = [], [], {}
    for label in labels:
        w = windows[label["window_id"]]
        sid = w["source_id"]
        src = references[sid]
        start = w["original_start_ms"]
        ready = not label["invalid"] and label["verdict"] == "ready"
        url = src["watch_url"]
        record = dict(window_id=w["window_id"], source_id=sid, group=src["group"], split=sources[sid]["split"],
                      window_start_ms=start, window_end_ms=w["original_end_ms"],
                      teacher_verdict="invalid" if label["invalid"] else label["verdict"],
                      clip_start_ms=start + label["start_ms"] if ready else None,
                      payoff_ms=start + label["payoff_ms"] if ready else None,
                      clip_end_ms=start + label["end_ms"] if ready else None,
                      review_url=url + "?start=" + str((start + label["start_ms"] if ready else start) // 1000) + "s",
                      editor_verdict=None)
        review.append(record)
        blind.append(dict(window_id=w["window_id"], window_url=url + f"?start={start // 1000}s",
                          window_start_ms=start, window_end_ms=w["original_end_ms"], editor_verdict="",
                          relative_start_s="", relative_payoff_s="", relative_end_s="", note=""))
        if ready and (sid not in best or label["score"] > best[sid][0]["score"]):
            best[sid] = (label, w, record)
    write_rows(RU / "review-queue.jsonl", review)
    spreadsheet(RU / "review-queue.csv", review)
    spreadsheet(RU / "blind-windows.csv", sorted(blind, key=lambda r: hashlib.sha256(r["window_id"].encode()).digest()))
    examples = SPEECH / "examples"
    examples.mkdir(exist_ok=True)
    index = []
    for sid, (label, w, record) in best.items():
        start_s = (w["start_ms"] + label["start_ms"]) / 1000
        duration = (label["end_ms"] - label["start_ms"]) / 1000
        clip = examples / (sid + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(start_s), "-i", str(ROOT / sources[sid]["path"]),
                        "-t", str(duration), "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-c:a", "aac",
                        "-b:a", "80k", "-movflags", "+faststart", str(clip)], check=True)
        index.append(dict(source=sid, path=str(clip.relative_to(ROOT)), window=w["window_id"],
                          reason=label["reason"], duration_s=duration, source_link=record["review_url"]))
    (examples / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2))
    stats = dict(sources=len(sources), windows=len(windows), ready=sum(r["teacher_verdict"] == "ready" for r in review),
                 verdicts=dict(Counter(r["teacher_verdict"] for r in review)),
                 by_source={sid: dict(Counter(r["teacher_verdict"] for r in review if r["source_id"] == sid)) for sid in sources},
                 train=len(train), holdout=len(holdout))
    (RU / "counts.json").write_text(json.dumps(stats, indent=2))
    print(stats)


if __name__ == "__main__":
    main()
