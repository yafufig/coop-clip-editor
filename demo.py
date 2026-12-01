#!/usr/bin/env python3
"""Build the offline editor review from local source media and prediction JSONL."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


from evaluate import classify_prediction, intersection_over_union

ROOT = Path(__file__).resolve().parent
FRONTEND = ("index.html", "styles.css", "app.js")


def jsonl(path):
    with path.open(encoding="utf-8") as file:
        for number, line in enumerate(file, start=1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"{path.name}:{number}: {error.msg}") from error


def resolve_input(root, value):
    if not isinstance(value, str) or not value:
        return None
    requested = Path(value)
    if requested.is_absolute():
        return requested if requested.is_file() else None
    for base in (root, root / "data"):
        candidate = base / requested
        if candidate.is_file():
            return candidate
    return None


def asset_key(path, *details):
    stat = path.stat()
    fingerprint = (str(path.resolve()), stat.st_size, stat.st_mtime_ns, *details)
    return sha256(repr(fingerprint).encode()).hexdigest()[:16]


def render_segment(source, media, start, end):
    name = f"clip-{asset_key(source, 'h264-720-v1', start, end)}.mp4"
    destination = media / name
    if destination.exists():
        return f"media/{name}"

    with tempfile.NamedTemporaryFile(dir=media, suffix=".mp4", delete=False) as file:
        temporary = Path(file.name)
    try:
        process = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{start / 1000:.3f}",
                "-i", str(source), "-t", f"{(end - start) / 1000:.3f}", "-map", "0:v:0",
                "-map", "0:a:0?", "-vf", r"scale=min(720\,iw):-2", "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "26", "-threads", "2", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(temporary),
            ],
            capture_output=True,
            text=True,
        )
        if process.returncode:
            print(f"Skipped a clip starting at {start} ms: {process.stderr.strip()}", file=sys.stderr)
            return None
        temporary.replace(destination)
        return f"media/{name}"
    finally:
        temporary.unlink(missing_ok=True)


def copy_board(root, media, value):
    board = resolve_input(root, value)
    if not board or board.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        return None
    name = f"board-{asset_key(board)}{board.suffix.lower()}"
    destination = media / name
    if not destination.exists():
        shutil.copyfile(board, destination)
    return f"media/{name}"


def normalize_transcript(transcript, start, end):
    if isinstance(transcript, str):
        return [{"start_ms": None, "end_ms": None, "text": transcript}] if transcript.strip() else []
    if not isinstance(transcript, list):
        return []

    rows = []
    for line in transcript:
        if not isinstance(line, dict) or not line.get("text"):
            continue
        start_ms = line.get("start_ms", line.get("t0_ms"))
        end_ms = line.get("end_ms", line.get("t1_ms"))
        if type(start_ms) is int and type(end_ms) is int and 0 <= start_ms < end_ms <= end - start:
            rows.append({"start_ms": start + start_ms, "end_ms": start + end_ms, "text": str(line["text"])})
        else:
            rows.append({"start_ms": None, "end_ms": None, "text": str(line["text"])})
    return rows


def captions(lines, start, end, english):
    return [{"start": line["start_ms"] - start, "end": line["end_ms"] - start,
             "ru": line["text"], "en": english.get(line["text"])}
            for line in lines if line["start_ms"] is not None
            and start <= line["start_ms"] < line["end_ms"] <= end]


def parse_entry(method, row, start, end, source, media, skip_media):
    if row is None:
        return {
            "method": method, "verdict": "missing", "score": None, "clip": None,
            "start_ms": None, "end_ms": None, "payoff_ms": None, "reason": "",
        }

    verdict = classify_prediction(row, end - start)
    valid = verdict == "ready"
    start_ms = start + row["start_ms"] if valid else None
    end_ms = start + row["end_ms"] if valid else None
    payoff = row.get("payoff_ms")
    payoff_ms = start + payoff if valid and type(payoff) is int and row["start_ms"] <= payoff < row["end_ms"] else None
    score = row.get("score")
    if type(score) not in {int, float} or not math.isfinite(score):
        score = None
    return {
        "method": method,
        "verdict": verdict,
        "score": score,
        "clip": render_segment(source, media, start_ms, end_ms) if valid and source and not skip_media else None,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "payoff_ms": payoff_ms,
        "reason": str(row.get("reason") or ""),
    }


def load_runs(run_dir, requested):
    paths = {path.stem: path for path in sorted(run_dir.glob("*.jsonl"))}
    if requested:
        paths = {method: paths[method] for method in requested}

    runs = {}
    for method, path in paths.items():
        seen = {}
        for row in jsonl(path):
            key = row["window_id"]
            if key in seen:
                raise ValueError(f"{path.name}: duplicate prediction for {key}")
            seen[key] = row
        runs[method] = seen
    return runs


def select_windows(windows, sources, runs, requested, limit):
    eligible = [w for w in windows if any(w["window_id"] in run for run in runs.values())]
    heldout = [w for w in eligible if (w.get("split") or sources[w["source_id"]].get("split")) in {"test", "holdout", "heldout"}]
    pool = heldout or eligible
    nominations = set()
    for method, run in runs.items():
        by_source = {}
        for window in pool:
            key = window["window_id"]
            row = run.get(key)
            if row is None or classify_prediction(row, window["end_ms"] - window["start_ms"]) != "ready":
                continue
            offset = window["start_ms"]
            bounds = offset + row["start_ms"], offset + row["end_ms"]
            by_source.setdefault(window["source_id"], []).append((-row["score"], key, bounds))
        for candidates in by_source.values():
            chosen = []
            for _, key, bounds in sorted(candidates):
                if any(intersection_over_union(bounds, other) > 0.5 for other in chosen):
                    continue
                chosen.append(bounds)
                nominations.add((method, key))
                if len(chosen) == 3:
                    break
    ids = {key for _, key in nominations}
    selected = [w for w in pool if w["window_id"] in ids]
    if requested:
        by_id = {w["window_id"]: w for w in windows}
        return [by_id[key] for key in requested], "Selected examples", nominations
    if not selected:
        selected = pool[:1]
    return selected[:limit], "Held-out examples" if heldout else "Selected examples", nominations

def build(root, methods, window_ids, limit, skip_media):
    data = root / "data"
    output = root / "demo"
    media = output / "media"
    media.mkdir(parents=True, exist_ok=True)

    source_path = data / "sources.json"
    windows_path = data / "windows.jsonl"
    source_rows = json.loads(source_path.read_text(encoding="utf-8")) if source_path.is_file() else []
    sources = {source["source_id"]: source for source in source_rows}
    windows = list(jsonl(windows_path)) if windows_path.is_file() else []
    runs = load_runs(root / "runs", methods)
    selected, selection, nominations = select_windows(windows, sources, runs, window_ids, limit)

    payload = {"selection": selection, "methods": list(runs), "windows": []}
    english = json.loads((ROOT / "demo/english.json").read_text(encoding="utf-8"))
    for window in selected:
        key = window["window_id"]
        source_id = window["source_id"]
        start, end = window["start_ms"], window["end_ms"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ValueError(f"{key}: invalid window range")
        source_meta = sources.get(source_id, {})
        source = resolve_input(root, source_meta.get("path"))
        entries = [
            parse_entry(method, run.get(key), start, end, source, media, skip_media)
            for method, run in runs.items()
        ]
        lines = normalize_transcript(window.get("transcript"), start, end)
        for entry in entries:
            if entry["clip"]:
                entry["captions"] = captions(lines, entry["start_ms"], entry["end_ms"], english)
            entry["nominated"] = (entry["method"], key) in nominations
        payload["windows"].append({
            "id": key,
            "source_id": source_id,
            "start_ms": start,
            "end_ms": end,
            "context": render_segment(source, media, start, end) if source and not skip_media else None,
            "board": copy_board(root, media, window.get("board", window.get("board_path"))),
            "transcript": lines,
            "captions": captions(lines, start, end, english),
            "entries": entries,
        })

    if any({"loudness","base-vlm"} <= {e["method"] for e in w["entries"] if e["clip"]}
           for w in payload["windows"]):
        payload["walkthrough"] = "walkthrough.mp4"
    if output != ROOT / "demo":
        for asset in FRONTEND:
            shutil.copyfile(ROOT / "demo" / asset, output / asset)
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    with tempfile.NamedTemporaryFile(dir=output, mode="w", encoding="utf-8", delete=False) as file:
        file.write(f"globalThis.DEMO_DATA = {encoded};\n")
        temporary = Path(file.name)
    temporary.replace(output / "data.js")
    # Reviewers get a stand-alone page whose data omits identities, confidence and rationales.
    blind_windows = []
    for window in payload["windows"]:
        entries = [
            {key: value for key, value in entry.items() if key not in {"method", "score", "reason", "payoff_ms"}}
            for entry in window["entries"] if entry["nominated"] and entry["clip"]
        ]
        if entries:
            blind_windows.append({"id": window["id"], "source_id": window["source_id"],
                                  "start_ms": window["start_ms"], "end_ms": window["end_ms"],
                                  "entries": sorted(entries, key=lambda e: e["clip"]), "transcript": []})
    blind = {"selection":selection, "anonymous":True, "windows":blind_windows}
    encoded_blind = json.dumps(blind, ensure_ascii=False).replace("<", r"\u003c")
    (output / "blind-data.js").write_text(f"globalThis.DEMO_DATA = {encoded_blind};\n", encoding="utf-8")
    page = (output / "index.html").read_text(encoding="utf-8")
    (output / "review.html").write_text(page.replace('src="data.js"', 'src="blind-data.js"'), encoding="utf-8")
    return output, payload


def build_walkthrough(output, payload):
    """Show both complete cuts from the first shared example with readable English subtitles."""
    from PIL import Image, ImageDraw, ImageFont

    pair = ("loudness", "base-vlm")
    for row in payload["windows"]:
        entries = {entry["method"]: entry for entry in row["entries"] if entry["clip"]}
        if all(method in entries for method in pair):
            break
    else:
        return
    entries = {entry["method"]: entry for entry in row["entries"]}
    methods = [*pair, *(["qwen"] if "qwen" in entries else [])]
    with tempfile.TemporaryDirectory() as working:
        folder = Path(working)
        parts = []
        for j, method in enumerate(methods, 1):
            entry = entries[method]
            name = {"loudness":"Loudness peak", "base-vlm":"GPT-6.1 Terra", "qwen":"Qwen3.5-4B"}[method]
            if not entry["clip"]:
                screen = Image.new("RGB", (720,540), "#161020")
                draw = ImageDraw.Draw(screen)
                header = ImageFont.load_default(size=34)
                small = ImageFont.load_default(size=19)
                draw.text((40,180), f"{j} / {len(methods)}    {name}", font=header, fill="#e9d8fc")
                status = {"reject":"The model declined to propose a cut.",
                          "invalid":"The output did not contain valid boundaries.",
                          "missing":"No output was available for this window."}
                draw.text((40,245),status.get(entry["verdict"],"Clip unavailable."), font=small,fill="white")
                card = folder / "status.png"
                screen.save(card)
                part = folder / f"part{j}.mp4"
                subprocess.run(["ffmpeg","-v","error","-nostdin","-y","-loop","1","-framerate","10",
                                "-i",str(card),"-f","lavfi","-i","anullsrc=r=44100:cl=mono","-t","3",
                                "-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac",str(part)],check=True)
                parts.append(part)
                continue
            inputs = ["-i", str(output / entry["clip"])]
            base = "[0:v]scale=720:404,pad=720:540:0:58:color=0x161020"
            times = f'{entry["start_ms"]/1000:g} – {entry["end_ms"]/1000:g} s'
            layers = [(f"{j} / {len(methods)}    {name}     |    {times}    |    Scripted co-op", 0, None)]
            for line in entry.get("captions", []):
                if line["en"]:
                    layers.append((line["en"], line["start"]/1000, line["end"]/1000))
            filters = [base + "[frame0]"]
            for layer, (text, start, end) in enumerate(layers):
                pic = Image.new("RGBA", (720, 58), (22, 16, 32, 255))
                draw = ImageDraw.Draw(pic)
                try:
                    font = ImageFont.truetype("DejaVuSans.ttf", 20 if layer == 0 else 17)
                except OSError:
                    font = ImageFont.load_default(size=20 if layer == 0 else 17)
                draw.text((360, 28), text, fill="#e9d8fc", anchor="mm", font=font)
                path = folder / f"{j}-{layer}.png"
                pic.save(path)
                inputs.extend(["-i", str(path)])
                enabled = "" if end is None else f":enable='between(t,{start},{end})'"
                y = 0 if layer == 0 else 469
                filters.append(f"[frame{layer}][{layer+1}:v]overlay=0:{y}{enabled}[frame{layer+1}]")
            part = folder / f"part{j}.mp4"
            subprocess.run(["ffmpeg","-v","error","-nostdin","-y",*inputs,"-filter_complex",";".join(filters),
                            "-map",f"[frame{len(layers)}]","-map","0:a:0?","-c:a","aac","-ar","44100","-ac","1","-r","10","-c:v","libx264",
                            "-crf","23","-preset","veryfast","-pix_fmt","yuv420p",str(part)], check=True)
            parts.append(part)
        listing = folder / "parts.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in parts),encoding="utf-8")
        subprocess.run(["ffmpeg","-v","error","-nostdin","-y","-f","concat","-safe","0","-i",str(listing),
                        "-c","copy","-movflags","+faststart",str(output/"walkthrough.mp4")],check=True)


def comma_list(value):
    return list(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--window-ids", type=comma_list, default=[], help="Comma-separated input window IDs")
    parser.add_argument("--methods", type=comma_list, default=[], help="Comma-separated run file stems")
    parser.add_argument("--limit", type=int, default=None, help="Optional maximum displayed windows; defaults to all top picks")
    parser.add_argument("--skip-media", action="store_true", help="Build a metadata-only review")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    try:
        output, payload = build(args.root.resolve(), args.methods, args.window_ids, args.limit, args.skip_media)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"Demo build failed: {error}\n")
    if not args.skip_media:
        build_walkthrough(output, payload)
    clip_count = sum(bool(entry["clip"]) for window in payload["windows"] for entry in window["entries"])
    print(f"{output / 'index.html'}  |  {len(payload['windows'])} examples  |  {clip_count} playable predictions")


if __name__ == "__main__":
    main()
