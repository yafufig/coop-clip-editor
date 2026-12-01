"""Build the Adaption pilot from in-repo scenario labels and storyboard bytes."""
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
def read(path):
    return [json.loads(s) for s in (ROOT/path).read_text().splitlines() if s.strip()]

def main():
    windows = {r["window_id"]:r for r in read("data/windows.jsonl")}
    labels = read("data/pilot_labels.jsonl")
    records = []
    for label in labels[:20]:
        w = windows[label["window_id"]]
        image = io.BytesIO()
        with Image.open(ROOT/w["board"]) as im:
            im.convert("RGB").save(image,format="JPEG",quality=82)
        b = image.getvalue()
        prompt = ("Оцени пригодность окна для самостоятельного клипа кооп-стрима длиной 15–30 секунд. "
                  "Верни verdict, score, start_ms, payoff_ms, end_ms и reason. Таймкоды относительно окна. "
                  "Для reject границы null. Расшифровка: " + json.dumps(w["transcript"],ensure_ascii=False))
        completion = {k:label[k] for k in ("verdict","start_ms","payoff_ms","end_ms","reason","score") if k in label}
        records.append(dict(window_id=w["window_id"],prompt=prompt,completion=json.dumps(completion,ensure_ascii=False),
                            image="data:image/jpeg;base64,"+base64.b64encode(b).decode(),board_sha256=hashlib.sha256(b).hexdigest()))
    if len(records)!=20:
        raise ValueError(f"Expected 20 rows, found {len(records)}")
    p=ROOT/"platform/original.jsonl"
    p.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in records))
    print(f"{len(records)} windows, {p.stat().st_size} bytes")
if __name__=="__main__":
    main()
