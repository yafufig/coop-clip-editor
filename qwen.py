"""Run the prompt-only Qwen3.5-4B baseline on six-frame boards with llama.cpp."""
import argparse
import base64
import io
import json
import math
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from infer import PROMPT, ROOT, SCHEMA, rows

MODEL = "Qwen3.5-4B-Q4_K_M"


def timestamp(ms, mode):
    seconds = round(ms / 1000)
    return str(seconds) if mode == "seconds" else f"[T{seconds:02d}]"


def image_uri(path, neutral):
    with Image.open(path) as source:
        board = Image.new("RGB", source.size, "#707070") if neutral else source.convert("RGB")
        image = io.BytesIO()
        board.save(image, format="JPEG", quality=95)
    return "data:image/jpeg;base64," + base64.b64encode(image.getvalue()).decode("ascii")


def predict(window, endpoint, mode, neutral):
    duration = window["end_ms"] - window["start_ms"]
    cues = [[timestamp(t["t0_ms"], mode), timestamp(t["t1_ms"], mode), t["text"]]
            for t in window["transcript"]]
    inputs = {"duration": timestamp(duration, mode), "transcript": cues}
    instructions = "целые секунды в строке" if mode == "seconds" else "строки вида [T05], [T26]"
    prompt = PROMPT + "\nФормат времени — " + instructions + ".\n" + json.dumps(inputs, ensure_ascii=False)
    content = [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {
        "url": image_uri(ROOT / window["board"], neutral)}}]
    data = {"model": MODEL, "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "clip", "strict": True, "schema": SCHEMA}},
            "temperature": 0.0, "max_tokens": 320, "seed": 17,
            "chat_template_kwargs": {"enable_thinking": False}}
    request = urllib.request.Request(endpoint, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            result = json.load(response)["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as error:
        raise RuntimeError(error.read().decode()[:900]) from error
    try:
        answer = json.loads(result)
    except (TypeError, ValueError):
        answer = {}
    if not isinstance(answer, dict):
        answer = {}
    verdict = answer.get("verdict")
    score = answer.get("score")
    score_valid = type(score) in (float, int) and math.isfinite(score) and 0 <= score <= 1
    out = {"window_id": window["window_id"], "model": MODEL, "verdict": verdict,
           "score": score if score_valid else 0.0, "reason": answer.get("reason", ""),
           "raw_response": answer or result}
    for key in ("start", "payoff", "end"):
        value = answer.get(key)
        match = re.fullmatch(r"(\d+)" if mode == "seconds" else r"\[T(\d{2})\]", str(value))
        out[key + "_ms"] = int(match[1]) * 1000 if match else None
    a, p, b = [out[k + "_ms"] for k in ("start", "payoff", "end")]
    valid_reject = verdict == "reject" and all(k in answer and answer[k] is None for k in ("start", "payoff", "end"))
    valid_ready = verdict == "ready" and None not in (a, p, b) and 0 <= a <= p < b <= duration and 15000 <= b - a <= 30000
    out["invalid"] = not (score_valid and (valid_ready or valid_reject))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, default=ROOT / "data/windows.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "runs/qwen.jsonl")
    parser.add_argument("--endpoint", default="http://127.0.0.1:18142/v1/chat/completions")
    parser.add_argument("--mode", choices=["seconds", "tokens"], default="seconds")
    parser.add_argument("--split", choices=["all", "train", "dev", "test"], default="all")
    parser.add_argument("--neutral", action="store_true")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    windows = [r for r in rows(args.windows) if args.split == "all" or r["split"] == args.split]
    windows.sort(key=lambda r: r["split"] != "test")
    if not windows:
        parser.error("No windows match the requested split")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    partial = args.out.with_suffix(".partial")
    with ThreadPoolExecutor(max_workers=args.jobs) as executor, partial.open("w") as stream:
        for record in executor.map(lambda w: predict(w, args.endpoint, args.mode, args.neutral), windows):
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
    partial.replace(args.out)
