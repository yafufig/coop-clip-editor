"""Audit unchanged source images and strict editor decisions in an Adaptive Data export."""
import argparse
import base64
import hashlib
import io
import re
import json
from pathlib import Path
from statistics import median

from PIL import Image, ImageChops, ImageStat

from compare import answer, load, valid


def image_bytes(value):
    if isinstance(value, dict):
        value = value.get("bytes")
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("data:"):
        value = value.partition(",")[2]
    try:
        return base64.b64decode(value, validate=True)
    except ValueError:
        return None


def strict_valid(decision, duration):
    return valid(decision, duration) and isinstance(decision["reason"], str) and bool(decision["reason"].strip())


def unpack_decision(value):
    if isinstance(value, str):
        fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", value, re.S | re.I)
        if fenced:
            return answer(fenced.group(1))
    return answer(value)


def thumbnail(value):
    with Image.open(io.BytesIO(value)) as img:
        return img.convert("RGB").resize((96, 48), Image.Resampling.LANCZOS)


def distance(first, second):
    return sum(ImageStat.Stat(ImageChops.difference(first, second)).mean) / 3


def lookup(rows, field, value):
    if value is None:
        return None
    return next((r["window_id"] for r in rows if r.get(field) == value), None) if sum(
        r.get(field) == value for r in rows) == 1 else None


def audit(source, exported):
    indexed = {r["window_id"]: r for r in source}
    thumbnails = {r["window_id"]: thumbnail(image_bytes(r["image"])) for r in source}
    matched = set()
    joined, details = [], []
    for out in exported:
        raw_image = image_bytes(out.get("original_image", out.get("image")))
        image_hash = hashlib.sha256(raw_image).hexdigest() if raw_image else None
        original_prompt = out.get("original_prompt", out.get("prompt"))
        original_completion = out.get("original_completion", out.get("completion"))
        key = out.get("window_id")
        by_image = lookup(source, "board_sha256", image_hash)
        by_prompt = lookup(source, "prompt", original_prompt)
        evidence = {value for value in (key, by_image, by_prompt) if value is not None}
        if len(evidence) != 1:
            raise ValueError(f"Unmatched or inconsistent source evidence in row {len(joined) + 1}")
        wid = evidence.pop()
        if wid in matched:
            raise ValueError(f"Export contains a duplicate for {wid}")
        original = indexed[wid]
        matched.add(wid)
        enhanced = out["enhanced_completion"]
        before = answer(original["completion"])
        after = unpack_decision(enhanced)
        if raw_image:
            exported_thumb = thumbnail(raw_image)
            distances = sorted((distance(exported_thumb, image), source_id) for source_id, image in thumbnails.items())
            visual_match = distances[0][1] == wid and (len(distances) == 1 or distances[0][0] < distances[1][0])
        else:
            distances, visual_match = [], False
        duration = original["end_ms"] - original["start_ms"]
        okay = strict_valid(after, duration)
        ready_pair = okay and before["verdict"] == after["verdict"] == "ready"
        joined.append(dict(original, enhanced_prompt=out.get("enhanced_prompt"), enhanced_completion=after if after else enhanced, raw_enhanced_completion=enhanced))
        details.append(dict(window_id=wid, explicit_window_id=(key == wid), same_image=image_hash == original["board_sha256"],
                            same_source_prompt=original["prompt"] == original_prompt,
                            nearest_image_matches=visual_match,
                            thumbnail_mean_absolute_difference=distances[0][0] if visual_match else None,
                            strictly_valid_export=strict_valid(answer(enhanced), duration),
                            same_source_completion=before == answer(original_completion),
                            source_columns_in_export=sorted(set(original).intersection(out)),
                            before_valid=strict_valid(before, duration), after_valid=okay,
                            before=before["verdict"], after=after.get("verdict") if okay else "invalid",
                            same_bounds=(before["start_ms"], before["end_ms"]) == (after.get("start_ms"), after.get("end_ms")) if ready_pair else None,
                            start_shift_ms=after["start_ms"] - before["start_ms"] if ready_pair else None,
                            end_shift_ms=after["end_ms"] - before["end_ms"] if ready_pair else None,
                            includes_original_payoff=after["start_ms"] <= before["payoff_ms"] < after["end_ms"] if ready_pair else None))
    comparable = [d for d in details if d["same_bounds"] is not None]
    counts = {field: sum(d[field] for d in details) for field in
              ("explicit_window_id","same_image","same_source_prompt","same_source_completion","before_valid","strictly_valid_export","after_valid","nearest_image_matches")}
    summary = dict(source_rows=len(source), export_rows=len(exported), paired=len(joined), **counts,
                   unchanged_verdict=sum(d["before"] == d["after"] for d in details),
                   ready_before=sum(d["before"] == "ready" for d in details), ready_after=sum(d["after"] == "ready" for d in details),
                   comparable_ready=len(comparable), same_bounds=sum(d["same_bounds"] for d in comparable),
                   includes_original_payoff=sum(d["includes_original_payoff"] for d in comparable),
                   median_absolute_start_shift_ms=median(abs(d["start_shift_ms"]) for d in comparable) if comparable else None,
                   median_absolute_end_shift_ms=median(abs(d["end_shift_ms"]) for d in comparable) if comparable else None,
                   missing_ids=sorted(set(indexed)-matched))
    return joined, dict(summary=summary, rows=details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "export", "pairs", "report"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--adapted-import", type=Path, help="Write normalized completions alongside original image bytes")
    args = parser.parse_args()
    pairs, report = audit(load(args.source), load(args.export))
    args.pairs.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in pairs))
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    if args.adapted_import:
        dataset = []
        for pair in pairs:
            duration = pair["end_ms"] - pair["start_ms"]
            enhanced = pair["enhanced_completion"]
            if not isinstance(enhanced, dict) or not strict_valid(enhanced, duration):
                raise ValueError(f"Invalid adapted target for {pair['window_id']}")
            record = {k: v for k, v in pair.items() if k not in ("enhanced_prompt", "enhanced_completion", "raw_enhanced_completion")}
            record["completion"] = json.dumps(enhanced, ensure_ascii=False)
            record["annotation_origin"] = "adaption_adaptive_data_machine_proposal"
            dataset.append(record)
        args.adapted_import.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in dataset))
    print(json.dumps(report["summary"], indent=2))
