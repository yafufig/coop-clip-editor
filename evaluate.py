#!/usr/bin/env python3
"""Evaluate editorial picks and paired Adaptive Data rows with local, versionable files."""

import argparse
from array import array
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path
import random
from statistics import mean
import subprocess
import sys
import tempfile


AUDIO_RATE = 8_000
BLOCK_MS = 500
CLIP_MS = 30_000
MIN_CLIP_MS = 15_000
REVIEW_COLUMNS = ("blind_id", "source_id", "path", "start_ms", "end_ms", "ready", "notes")
AUDIT_COLUMNS = (
    "pair_id", "window_id", "a_prompt", "a_completion", "b_prompt", "b_completion",
    "a_ok", "b_ok", "winner", "notes",
)


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value):
    return sha256(compact_json(value).encode("utf-8")).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def index(rows, field):
    result = {}
    for row in rows:
        key = row.get(field)
        if not isinstance(key, str) or not key or key in result:
            raise ValueError(f"{field} отсутствует или повторяется: {key!r}")
        result[key] = row
    return result


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(compact_json(row) + "\n" for row in rows), encoding="utf-8")


def write_csv(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def load_manifest(root):
    source_data = read_json(root / "data/sources.json")
    sources = index(source_data, "source_id")
    windows = index(read_jsonl(root / "data/windows.jsonl"), "window_id")
    for source in sources.values():
        for field in ("group", "path"):
            if not isinstance(source.get(field), str) or not source[field].strip():
                raise ValueError(f"{source['source_id']}: отсутствует {field}")
    for window in windows.values():
        a, b = window.get("start_ms"), window.get("end_ms")
        if window.get("source_id") not in sources or not (integer(a) and integer(b) and 0 <= a < b):
            raise ValueError(f"Некорректное окно {window['window_id']}")
    return sources, windows


def split(args):
    sources, windows = load_manifest(args.root)
    declared = {}
    for row in sources.values():
        if "split" not in row:
            continue
        group, placement = row["group"], row["split"]
        if placement not in {"train", "dev", "test", "demo"} or declared.setdefault(group, placement) != placement:
            raise ValueError(f"Недопустимое или конфликтующее разбиение группы {group}")
    groups = sorted({row["group"] for row in sources.values()})
    random.Random(args.seed).shuffle(groups)
    count = len(groups)
    test_count = max(1, count // 5) if count >= 2 else 0
    dev_count = max(1, count // 5) if count >= 3 else 0
    group_splits = {}
    for i, group in enumerate(groups):
        placement = "demo" if count < 2 else "train"
        if i < test_count:
            placement = "test"
        elif i < test_count + dev_count:
            placement = "dev"
        group_splits[group] = placement
    if declared:
        if declared.keys() != group_splits.keys():
            raise ValueError("Если задан split, назначьте его для всех групп")
        group_splits = declared
    source_splits = {key: group_splits[row["group"]] for key, row in sources.items()}
    window_splits = {key: source_splits[row["source_id"]] for key, row in windows.items()}
    result = {
        "seed": args.seed, "group_splits": group_splits, "source_splits": source_splits,
        "window_splits": window_splits, "window_counts": dict(Counter(window_splits.values())),
    }
    write_json(args.root / "review/splits.json", result)
    print(f"Группы — {dict(Counter(group_splits.values()))}. Окна — {result['window_counts']}.")


def source_path(root, filename):
    path = root / filename
    return path if path.exists() else root / "data" / filename


def audio_candidate(window, raw_pcm):
    start, end = window["start_ms"], window["end_ms"]
    duration = end - start
    base = {"window_id": window["window_id"], "score": 0.0, "verdict": "reject",
            "start_ms": None, "payoff_ms": None, "end_ms": None}
    raw_pcm.seek(start * AUDIO_RATE // 1000 * 2)
    samples = array("h")
    samples.frombytes(raw_pcm.read(duration * AUDIO_RATE // 1000 * 2))
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return dict(base, reason="Нет аудиосэмплов в окне")
    block_samples = AUDIO_RATE * BLOCK_MS // 1000
    energies = [
        sum(sample * sample for sample in samples[offset:offset + block_samples])
        / len(samples[offset:offset + block_samples])
        for offset in range(0, len(samples), block_samples)
    ]
    peak = max(range(len(energies)), key=energies.__getitem__)
    if energies[peak] == 0:
        return dict(base, reason="В окне тишина")
    payoff = min((len(samples) * 1000 // AUDIO_RATE) - 1, peak * BLOCK_MS + BLOCK_MS // 2)
    available_ms = min(duration, len(samples) * 1000 // AUDIO_RATE)
    clip_length = min(available_ms, CLIP_MS)
    if clip_length < MIN_CLIP_MS:
        return dict(base, reason="В окне меньше 15 секунд аудио")
    clip_start = max(0, min(available_ms - clip_length, payoff - 2 * clip_length // 3))
    clip_end = clip_start + clip_length
    rms = math.sqrt(energies[peak]) / 32768
    return dict(base, score=round(rms, 8), verdict="ready", start_ms=clip_start,
                payoff_ms=max(clip_start + 1, payoff), end_ms=clip_end,
                reason="Максимальный RMS на интервале 500 мс")


def loudness(args):
    sources, windows = load_manifest(args.root)
    by_source = defaultdict(list)
    for window in windows.values():
        by_source[window["source_id"]].append(window)
    rows = []
    issues = {}
    for key, source_windows in by_source.items():
        path = source_path(args.root, sources[key]["path"])
        with tempfile.TemporaryFile() as raw_pcm:
            cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
                   "-t", f"{max(row['end_ms'] for row in source_windows) / 1000:.3f}",
                   "-ac", "1", "-ar", str(AUDIO_RATE), "-f", "s16le", "pipe:1"]
            run = subprocess.run(cmd, stdout=raw_pcm, stderr=subprocess.PIPE, check=False)
            if run.returncode:
                issues[key] = run.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:]
                continue
            rows.extend(audio_candidate(window, raw_pcm) for window in source_windows)
    write_jsonl(args.root / "runs/loudness.jsonl", rows)
    print(f"Громкость рассчитана для {len(rows)}/{len(windows)} окон.")
    for key, errors in issues.items():
        print(f"{key} — {' '.join(errors)}", file=sys.stderr)


def classify_prediction(row, duration):
    points = [row.get(field) for field in ("start_ms", "payoff_ms", "end_ms")]
    score = row.get("score")
    if row.get("invalid") or type(score) not in (int, float) or not 0 <= score <= 1:
        return "invalid"
    if row.get("verdict") == "reject":
        fields = ("start_ms", "payoff_ms", "end_ms")
        return "reject" if all(field in row and row[field] is None for field in fields) else "invalid"
    if row.get("verdict") != "ready" or not all(integer(value) for value in points):
        return "invalid"
    start, payoff, end = points
    valid = 0 <= start <= payoff < end <= duration and MIN_CLIP_MS <= end - start <= CLIP_MS
    return "ready" if valid else "invalid"


def intersection_over_union(a, b):
    overlap = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    return overlap / (max(a[1], b[1]) - min(a[0], b[0]))


def select_windows(args, windows):
    if args.subset == "all":
        return windows
    splits = read_json(args.root / "review/splits.json")["window_splits"]
    if splits.keys() != windows.keys():
        raise ValueError("Разбиение устарело. Сначала запустите split.")
    return {key: row for key, row in windows.items() if splits[key] == args.subset}


def load_predictions(root, method):
    if not method or Path(method).name != method or method in {".", ".."}:
        raise ValueError(f"Некорректное имя метода: {method!r}")
    return index(read_jsonl(root / "runs" / f"{method}.jsonl"), "window_id")


def prepare_review(args):
    root = args.root
    sources, windows = load_manifest(root)
    windows = select_windows(args, windows)
    if not windows:
        raise ValueError(f"В разбиении {args.subset!r} нет окон. Для демонстрации доступно --subset all.")
    grouped = sorted({row["source_id"] for row in windows.values()})
    blind_clips = {}
    methods = {}
    for method in dict.fromkeys(args.methods):
        predictions = load_predictions(root, method)
        counters = Counter()
        candidates = defaultdict(list)
        for key, window in windows.items():
            row = predictions.get(key)
            if row is None:
                counters["missing"] += 1
                continue
            state = classify_prediction(row, window["end_ms"] - window["start_ms"])
            counters[state] += 1
            if state == "ready":
                bounds = window["start_ms"] + row["start_ms"], window["start_ms"] + row["end_ms"]
                candidates[window["source_id"]].append((row["score"], key, bounds))
        selected = {}
        for source in grouped:
            picks = []
            for _, window_id, bounds in sorted(candidates[source], key=lambda item: (-item[0], item[1])):
                if any(intersection_over_union(bounds, other[1]) > 0.5 for other in picks):
                    continue
                picks.append((window_id, bounds))
                if len(picks) == args.top:
                    break
            selected[source] = []
            for window_id, (start, end) in picks:
                key = digest([source, start, end, sources[source]["path"]])[:20]
                blind_clips[key] = {"blind_id": key, "source_id": source, "path": sources[source]["path"],
                                    "start_ms": start, "end_ms": end}
                selected[source].append({"blind_id": key, "window_id": window_id})
        methods[method] = {"prediction_counts": dict(counters), "selected": selected}
    sheet = root / "review/clip_blind.csv"
    previous = index(read_csv(sheet), "blind_id")
    rows = [
        dict(value, ready=previous.get(key, {}).get("ready", ""),
             notes=previous.get(key, {}).get("notes", ""))
        for key, value in sorted(blind_clips.items())
    ]
    random.Random(args.seed).shuffle(rows)
    write_json(root / "review/clip_key.json", {
        "subset": args.subset, "k": args.top, "source_count": len(grouped),
        "window_count": len(windows), "methods": methods,
    })
    write_csv(sheet, REVIEW_COLUMNS, rows)
    for position in (1, 2):
        separate = root / f"review/clip_reviewer_{position}.csv"
        previous = index(read_csv(separate), "blind_id")
        copy = [dict(row, ready=previous.get(row["blind_id"], {}).get("ready", ""),
                     notes=previous.get(row["blind_id"], {}).get("notes", "")) for row in rows]
        random.Random(args.seed + position).shuffle(copy)
        write_csv(separate, REVIEW_COLUMNS, copy)
    print(f"{len(rows)} клипов для слепой оценки, {len(grouped)} источников, top-{args.top}.")


def vote(value, allowed, label):
    answer = str(value or "").strip().lower()
    if answer and answer not in allowed:
        raise ValueError(f"{label}: допустимо {', '.join(allowed)}")
    return answer or None


def draw_bars(path, title, labels, footer):
    if not labels:
        return
    width, left = 850, 285
    height = 118 + 42 * len(labels)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">',
        f'<title>{escape(title)}</title>',
        '<rect width="100%" height="100%" fill="#f3f5ef"/>',
        f'<text x="24" y="35" font-family="system-ui,sans-serif" font-size="21" font-weight="650">{escape(title)}</text>',
    ]
    for i, (label, fraction) in enumerate(labels):
        y = 55 + i * 42
        lines.extend((
            f'<text x="24" y="{y+19}" font-size="13" font-family="system-ui,sans-serif">{escape(label)}</text>',
            f'<rect x="{left}" y="{y}" width="470" height="25" rx="3" fill="#dbe4d9"/>',
            f'<rect x="{left}" y="{y}" width="{round(470*fraction)}" height="25" rx="3" fill="#2b6449"/>',
            f'<text x="766" y="{y+18}" font-size="13" font-family="system-ui,sans-serif">{fraction:.0%}</text>',
        ))
    lines.append(f'<text x="24" y="{height-23}" font-size="13" fill="#3b5145" font-family="system-ui,sans-serif">{escape(footer)}</text>')
    lines.append("</svg>")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def adjudicate(args):
    directory = args.root / "review"
    source = index(read_csv(directory / "clip_blind.csv"), "blind_id")
    sheets = [index(read_csv(directory / f"clip_reviewer_{n}.csv"), "blind_id") for n in (1, 2)]
    if not source or any(set(table) != set(source) for table in sheets):
        raise ValueError("Both reviewers must use the same frozen clip set")
    file = directory / "clip_disagreements.csv"
    previous = index(read_csv(file), "blind_id")
    conflicts = []
    paired = agreed = 0
    for uid, row in source.items():
        first, second = [vote(sheet[uid].get("ready"), ("yes", "no"), uid) for sheet in sheets]
        resolved = ""
        if first and second:
            paired += 1
            if first == second:
                resolved = first
                agreed += 1
            else:
                old = previous.get(uid, {})
                if old.get("reviewer_1") == first and old.get("reviewer_2") == second:
                    resolved = vote(old.get("decision"), ("yes", "no"), uid) or ""
                conflicts.append(dict(blind_id=uid, reviewer_1=first, reviewer_2=second,
                                      decision=resolved, notes=old.get("notes", "")))
        row["ready"] = resolved
        if first and first == second:
            notes = [sheet[uid].get("notes", "").strip() for sheet in sheets]
            row["notes"] = notes[0] if notes[0] == notes[1] else ""
        elif first and second:
            row["notes"] = previous.get(uid, {}).get("notes", "")
    write_csv(file, ("blind_id", "reviewer_1", "reviewer_2", "decision", "notes"), conflicts)
    write_csv(directory / "clip_blind.csv", REVIEW_COLUMNS, source.values())
    write_json(directory / "reviewer_agreement.json", dict(unique_clips=len(source), both_reviewed=paired,
               agreement_count=agreed, agreement_fraction=agreed / paired if paired else None,
               unresolved=sum(not row["decision"] for row in conflicts)))
    print(f"Две оценки у {paired}/{len(source)} клипов. Совпало {agreed}.")


def score(args):
    directory = args.root / "review"
    key = read_json(directory / "clip_key.json")
    rows = index(read_csv(directory / "clip_blind.csv"), "blind_id")
    ratings = {uid: vote(row.get("ready"), ("yes", "no"), uid) for uid, row in rows.items()}
    if args.demo_ratings:
        ids = {(row["source_id"], row["start_ms"], row["end_ms"]): uid for uid, row in rows.items()}
        for row in read_csv(args.root / args.demo_ratings):
            uid = ids.get((row["source_id"], row["start_ms"], row["end_ms"]))
            if uid is None:
                continue
            rating = vote(row.get("rating"), ("ready", "recut", "reject"), uid)
            if rating:
                answer = "yes" if rating == "ready" else "no"
                if ratings[uid] and ratings[uid] != answer:
                    raise ValueError(f"Конфликт оценок по {uid}")
                ratings[uid] = answer
    report = {name: key[name] for name in ("k", "subset", "window_count", "source_count")}
    report["methods"] = {}
    chart = []
    per_source_chart = []
    reasons = Counter()
    for name, value in key["methods"].items():
        sources = [[ratings[clip["blind_id"]] for clip in clips] for clips in value["selected"].values()]
        picks = sum(map(len, sources))
        accepted = sum(row.count("yes") for row in sources)
        reviewed = accepted + sum(row.count("no") for row in sources)
        per_source = {}
        for source_id, clips in value["selected"].items():
            verdicts = [ratings[c["blind_id"]] for c in clips]
            per_source[source_id] = dict(selected=len(clips), reviewed=sum(v is not None for v in verdicts),
                                         accepted=sum(v == "yes" for v in verdicts) if all(verdicts) else None)
            if all(verdicts):
                per_source_chart.append((f"{name} · {source_id}", verdicts.count("yes") / key["k"]))
        counts = value["prediction_counts"]
        metric = None
        completion = reviewed == picks
        if completion and (reviewed or not picks):
            metric = mean(row.count("yes") / key["k"] for row in sources)
        quality = accepted / reviewed if reviewed else None
        report["methods"][name] = {
            "prediction_counts": counts, "per_source": per_source,
            "valid_prediction_rate": (counts.get("ready", 0) + counts.get("reject", 0)) / key["window_count"],
            "selected": picks, "reviewed": reviewed, "accepted": accepted,
            "review_complete": completion, "accepted_at_k": quality if completion else None,
            "acceptance_per_top_k_slot": metric,
            "mean_accepted_per_source": accepted / key["source_count"] if completion else None,
        }
        if metric is not None:
            chart.append((name, metric))
    reason_fields = ("missing_setup", "missing_payoff", "boundaries", "no_event", "other")
    for uid, rating in ratings.items():
        if rating == "no":
            note = rows[uid].get("notes", "").strip()
            category = note.split()[0].strip(",:") if note else "unclassified"
            reasons[category if category in reason_fields else "unclassified"] += 1
    report["edit_reasons_unique_rejected_clips"] = dict(reasons)
    write_json(directory / "clip_results.json", report)
    for filename, title, labels, footer in (
        ("accepted_by_source.svg", "Принятые слоты по записи и методу", per_source_chart,
         f"Каждая полная шкала соответствует {key['k']} слотам"),
        ("reasons.svg", "Причины отказа от готового клипа", [(reason, n / sum(reasons.values())) for reason, n in reasons.items()],
         f"Отклонено уникальных клипов: {sum(reasons.values())}"),
    ):
        path = directory / filename
        if labels:
            draw_bars(path, title, labels, footer)
        elif path.exists():
            path.unlink()
    chart_path = directory / "clip_results.svg"
    if chart:
        footer = f"{key['source_count']} источников · выборка {key['subset']} · только методы с завершённой оценкой"
        draw_bars(chart_path, f"Доля принятых слотов top-{key['k']}", chart, footer)
    elif chart_path.exists():
        chart_path.unlink()
    print(f"Оценено {sum(value is not None for value in ratings.values())}/{len(ratings)} уникальных клипов.")


def pick_field(row, fields):
    for field in fields:
        if field in row:
            return row[field]
    return None


def pair_source(row, version):
    return tuple(pick_field(row, (f"{version}_{field}", field)) for field in ("prompt", "completion"))


def display(value):
    return value if isinstance(value, str) else compact_json(value)


def json_target(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if isinstance(value, list) and value and isinstance(value[-1], dict):
        return json_target(value[-1].get("content"))
    return value if isinstance(value, dict) else None


def schema_signature(target):
    value = json_target(target)
    if value is None:
        return None
    verdict = value.get("verdict")
    points = [value.get(field) for field in ("start_ms", "payoff_ms", "end_ms")]
    if verdict == "reject":
        return (verdict,) if all(point is None for point in points) else None
    if verdict == "ready" and all(integer(point) for point in points):
        start, payoff, end = points
        if 0 <= start <= payoff < end and MIN_CLIP_MS <= end - start <= CLIP_MS:
            return (verdict, *points)
    return None


def score_reference(args):
    root = args.root
    _, windows = load_manifest(root)
    windows = select_windows(args, windows)
    refs = index(read_jsonl(root / args.labels), "window_id")
    targets = {}
    origins = Counter()
    for uid in sorted(refs.keys() & windows.keys()):
        row, window = refs[uid], windows[uid]
        reference = {"verdict": row.get("label", row.get("verdict")), "score": 1.0}
        for field in ("start_ms", "payoff_ms", "end_ms"):
            point = row.get(field)
            relative = args.times == "absolute" and integer(point)
            reference[field] = point - window["start_ms"] if relative else point
        if classify_prediction(reference, window["end_ms"] - window["start_ms"]) == "invalid":
            raise ValueError(f"Некорректные эталонные таймкоды в {uid}")
        targets[uid] = reference
        origins[row.get("annotation_origin", "unknown")] += 1
    if not targets:
        raise ValueError(f"Нет эталонных записей в выборке {args.subset!r}")
    methods = {}
    bars = []
    for method in dict.fromkeys(args.methods):
        predictions = load_predictions(root, method)
        counts, ious, payoff_errors = Counter(), [], []
        for uid, reference in targets.items():
            row, window = predictions.get(uid), windows[uid]
            state = "missing" if row is None else classify_prediction(row, window["end_ms"] - window["start_ms"])
            counts[state] += 1
            expected = reference["verdict"]
            counts["correct"] += state == expected
            if expected == "ready":
                counts["tp" if state == "ready" else "fn"] += 1
            elif state == "ready":
                counts["fp"] += 1
            if state == expected == "ready":
                bounds = (row["start_ms"], row["end_ms"])
                ref_bounds = (reference["start_ms"], reference["end_ms"])
                ious.append(intersection_over_union(bounds, ref_bounds))
                payoff_errors.append(abs(row["payoff_ms"] - reference["payoff_ms"]))
        denominator = 2 * counts["tp"] + counts["fp"] + counts["fn"]
        accuracy = counts["correct"] / len(targets)
        methods[method] = {"prediction_counts": dict(counts), "verdict_accuracy": accuracy,
                           "ready_f1": 2 * counts["tp"] / denominator if denominator else None,
                           "joint_ready_count": len(ious),
                           "mean_iou_on_joint_ready": mean(ious) if ious else None,
                           "mean_abs_payoff_error_ms_on_joint_ready": mean(payoff_errors) if payoff_errors else None}
        if counts["ready"] + counts["reject"]:
            bars.append((method, accuracy))
    result = {"subset": args.subset, "annotation_origins": dict(origins), "labeled_windows": len(targets),
              "labeled_sources": len({windows[uid]["source_id"] for uid in targets}),
              "reference_ready": sum(row["verdict"] == "ready" for row in targets.values()), "methods": methods}
    directory = root / "review"
    write_json(directory / "reference_results.json", result)
    chart = directory / "reference_results.svg"
    if bars:
        draw_bars(chart, "Совпадение вердикта с эталонной разметкой", bars,
                  f"{len(targets)} окон · {result['labeled_sources']} источников · {', '.join(origins)}")
    elif chart.exists():
        chart.unlink()
    print(f"{len(targets)} эталонных окон из выборки {args.subset}.")


def prepare_audit(args):
    directory = args.root / "review"
    raw = index(read_jsonl(args.root / args.raw), "window_id")
    adapted = index(read_jsonl(args.root / args.adapted), "window_id")
    rows, mapping = [], {}
    old = index(read_csv(directory / "audit_blind.csv"), "pair_id")
    check = Counter()
    paired = sorted(raw.keys() & adapted.keys())
    random.Random(args.seed).shuffle(paired)
    for window in paired:
        before = pair_source(raw[window], "original")
        after = pair_source(adapted[window], "enhanced")
        original_signature, enhanced_signature = schema_signature(before[1]), schema_signature(after[1])
        check["original_valid_response"] += original_signature is not None
        check["enhanced_valid_response"] += enhanced_signature is not None
        if original_signature is not None and enhanced_signature is not None:
            check["both_valid_responses"] += 1
            check["unchanged_verdict_and_times"] += original_signature == enhanced_signature
        if len(rows) == args.limit:
            continue
        key = digest([args.seed, window, before, after])[:20]
        a_is_adapted = int(digest([key, "side"])[-1], base=16) % 2 == 0
        a, b = (after, before) if a_is_adapted else (before, after)
        kept = old.get(key, {})
        mapping[key] = "a" if a_is_adapted else "b"
        rows.append({"pair_id": key, "window_id": window, "a_prompt": display(a[0]), "a_completion": display(a[1]),
                     "b_prompt": display(b[0]), "b_completion": display(b[1]), "a_ok": kept.get("a_ok", ""),
                     "b_ok": kept.get("b_ok", ""), "winner": kept.get("winner", ""), "notes": kept.get("notes", "")})
    write_json(directory / "audit_key.json", {
        "adapted_side": mapping, "raw_rows": len(raw), "adapted_rows": len(adapted),
        "matched_rows": len(paired), "raw_only_rows": len(raw.keys() - adapted.keys()),
        "adapted_only_rows": len(adapted.keys() - raw.keys()), "automatic_checks": dict(check),
    })
    write_csv(directory / "audit_blind.csv", AUDIT_COLUMNS, rows)
    print(f"{len(paired)} совпавших окон, {len(rows)} пар для слепого сравнения.")


def score_audit(args):
    directory = args.root / "review"
    key = read_json(directory / "audit_key.json")
    sheet = index(read_csv(directory / "audit_blind.csv"), "pair_id")
    outcome = Counter()
    accepted = Counter()
    n_paired_ok = 0
    for uid, side in key["adapted_side"].items():
        row = sheet[uid]
        winner = vote(row.get("winner"), ("a", "b", "tie"), uid)
        if winner == "tie":
            outcome["tie"] += 1
        elif winner:
            outcome["adapted" if winner == side else "original"] += 1
        a = vote(row.get("a_ok"), ("yes", "no"), uid)
        b = vote(row.get("b_ok"), ("yes", "no"), uid)
        if a and b:
            n_paired_ok += 1
            original, adapted = (b, a) if side == "a" else (a, b)
            accepted["original"] += original == "yes"
            accepted["adapted"] += adapted == "yes"
    paired_votes = sum(outcome.values())
    result = {k: v for k, v in key.items() if k != "adapted_side"}
    result.update(paired_votes=paired_votes, original_wins=outcome["original"], adapted_wins=outcome["adapted"],
                  ties=outcome["tie"], both_rated_rows=n_paired_ok,
                  original_acceptable=accepted["original"], adapted_acceptable=accepted["adapted"])
    write_json(directory / "audit_results.json", result)
    chart_path = directory / "audit_results.svg"
    if paired_votes:
        labels = [("Исходный лучше", "original"), ("После Adaptive Data лучше", "adapted"), ("Одинаково", "tie")]
        chart = [(label, outcome[state] / paired_votes) for label, state in labels]
        draw_bars(chart_path, "Слепое сравнение исходных и улучшенных примеров", chart,
                  f"{paired_votes} оценённых пар из {len(sheet)}")
    elif chart_path.exists():
        chart_path.unlink()
    print(f"Оценено {paired_votes}/{len(sheet)} пар. Пар с двумя оценками допустимости — {n_paired_ok}.")


def positive_int(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("Нужно целое число больше нуля")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    sub = parser.add_subparsers(dest="command", required=True)
    split_args = sub.add_parser("split")
    split_args.add_argument("--seed", type=int, default=42)
    split_args.set_defaults(handler=split)
    sub.add_parser("loudness").set_defaults(handler=loudness)
    clips = sub.add_parser("prepare-review")
    clips.add_argument("--methods", nargs="+", required=True)
    clips.add_argument("--top", type=positive_int, default=3)
    clips.add_argument("--seed", type=int, default=42)
    clips.add_argument("--subset", choices=("all", "train", "dev", "test", "demo"), default="test")
    clips.set_defaults(handler=prepare_review)
    sub.add_parser("adjudicate").set_defaults(handler=adjudicate)
    clip_score = sub.add_parser("score")
    clip_score.add_argument("--demo-ratings", type=Path)
    clip_score.set_defaults(handler=score)
    reference = sub.add_parser("score-reference")
    reference.add_argument("--methods", nargs="+", required=True)
    reference.add_argument("--labels", type=Path, default=Path("data/references.jsonl"))
    reference.add_argument("--times", choices=("local", "absolute"), default="local")
    reference.add_argument("--subset", choices=("all", "train", "dev", "test", "demo"), default="test")
    reference.set_defaults(handler=score_reference)
    data = sub.add_parser("prepare-audit")
    data.add_argument("--raw", type=Path, required=True)
    data.add_argument("--adapted", type=Path, required=True)
    data.add_argument("--limit", type=positive_int, default=50)
    data.add_argument("--seed", type=int, default=42)
    data.set_defaults(handler=prepare_audit)
    sub.add_parser("score-audit").set_defaults(handler=score_audit)
    args = parser.parse_args()
    try:
        args.handler(args)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(2, f"Ошибка — {error}\n")


if __name__ == "__main__":
    main()
