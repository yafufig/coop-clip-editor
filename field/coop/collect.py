"""Rebuild the DDNet candidate index from an official watchable.jsonl snapshot."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from urllib.parse import quote, urlencode
from uuid import UUID
import zlib

BASE = "https://ddnet.org/watch/"
OUT = Path(__file__).resolve().parent


def make_index(snapshot):
    seen_maps, seen_sessions, selected = set(), set(), []
    records = [json.loads(s) for s in snapshot.splitlines() if s]
    records.sort(key=lambda e: sha256(str(e.get("demo","")).encode()).digest())
    for r in records:
        if r.get("kind") != "team" or r.get("status") != "ok" or not r.get("demo"):
            continue
        uuid, game_map = str(UUID(r["uuid"])), r["map"]
        count = len(set(r.get("finishers", [])))
        if min(count,len(set(r.get("names",[])))) < 2 or uuid in seen_sessions or game_map in seen_maps:
            continue
        if not (30 <= float(r["time"]) <= 3600):
            continue
        seen_maps.add(game_map)
        seen_sessions.add(uuid)
        url = BASE+"?"+urlencode({"uuid":uuid,"time":r["time"]})
        selected.append(dict(replay_id=uuid,map=game_map,team_finishers=count,
                             run_duration_s=float(r["time"]),finished_epoch=r["ts"],
                             watch_url=url,official_record=BASE+"runs/"+uuid+".jsonl",
                             replay_url=BASE+"demos/"+quote(r["demo"],safe="")+"?"+urlencode({"v":r.get("rev","")})))
        if len(selected)==1200:
            break
    return selected


def candidate(r):
    # Some mirrors disregard Range. Close the pipe immediately after reading the header.
    with subprocess.Popen(["curl","-fsSL","--max-time","18","--range","0-16383",r["replay_url"]],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            raw=proc.stdout.read(16384)
        finally:
            proc.kill()
    if raw.startswith(b"\x1f\x8b"):
        raw=zlib.decompressobj(31).decompress(raw,512)
    if len(raw)<176 or raw[:7]!=b"TWDEMO\0" or raw[7] != 6:
        raise ValueError(f"Unexpected replay header for {r['replay_id']}")
    recorded_map=raw[72:136].split(b"\0")[0].decode("utf-8")
    if recorded_map!=r["map"]:
        raise ValueError(f"Replay map mismatch for {r['replay_id']}")
    duration=int.from_bytes(raw[152:156],"big")
    if duration<30:
        raise ValueError(f"Short replay: {duration}")
    finish=duration-3
    return dict(replay_id=r["replay_id"],map=r["map"],replay_header_s=duration,
                estimated_finish_s=finish,start_s=finish-21,end_s=finish+3,
                watch_from_start=r["watch_url"]+"#t="+str(finish-21),
                probe_header_sha256=sha256(raw[:176]).hexdigest(),label_status="unreviewed")


def write(path, records):
    path.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in records))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot",type=Path)
    args=p.parse_args()
    snapshot=args.snapshot.read_bytes()
    rows=make_index(snapshot)
    assert len({r["replay_id"] for r in rows})==len({r["map"] for r in rows})==len(rows)
    with ThreadPoolExecutor(max_workers=4) as pool:
        candidates=list(pool.map(candidate,rows[:24]))
    write(OUT/"replays.jsonl",rows)
    write(OUT/"finish_candidates.jsonl",candidates)
    print(f"{len(rows)} distinct maps and sessions, {len(candidates)} playable finish candidates")
    print("Source snapshot sha256:",sha256(snapshot).hexdigest())
