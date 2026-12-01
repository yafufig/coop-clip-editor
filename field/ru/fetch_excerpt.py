"""Fetch one fixed excerpt from the broadcaster's PeerTube HLS rendition."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent


def text(url):
    return subprocess.check_output(["curl", "-fsSL", "--retry", "2", "--max-time", "25", url]).decode()


def byte_range(url, offset, length, path):
    with path.open("wb") as file:
        subprocess.run(["curl", "-fsSL", "--retry", "2", "--max-time", "180", "--max-filesize", str(length),
                        "--range", f"{offset}-{offset+length-1}", url], stdout=file, check=True)
    if path.stat().st_size != length:
        raise ValueError(f"The origin did not return the requested range of {length} bytes")


def fetch(source, destination):
    meta = json.loads(text(source["metadata_url"]))
    if not meta.get("downloadEnabled") or meta["licence"]["label"] != source["recording_license_as_listed"]:
        raise ValueError("The publisher changed download or licensing metadata")
    files = [f for p in meta["streamingPlaylists"] for f in p["files"]
             if f["resolution"]["id"] > 0 and f.get("hasAudio", True) is not False and f.get("hasVideo", True) is not False]
    f = min(files, key=lambda a: a["resolution"]["id"])
    hls = text(f["playlistUrl"])
    header = re.search(r'#EXT-X-MAP:.*BYTERANGE="(\d+)@(\d+)"', hls)
    if not header:
        raise ValueError("A byte-range HLS recording is required")
    start = source["excerpt_source_start_s"]
    duration = source["excerpt_duration_s"]
    selected, time = [], 0.0
    for seconds, length, offset in re.findall(r'#EXTINF:([\d.]+),[^\n]*\n#EXT-X-BYTERANGE:(\d+)@(\d+)', hls):
        end = time + float(seconds)
        if end > start and time < start + duration + 1:
            selected.append((time, int(offset), int(length)))
        time = end
    if not selected or time + 0.1 < start + duration:
        raise ValueError("Source is too short for this interval")
    for previous, following in zip(selected, selected[1:]):
        if previous[1] + previous[2] != following[1]:
            raise ValueError("Unexpected gap in HLS byte ranges")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        tmp = Path(tmp)
        media, body = tmp/"media.mp4", tmp/"packets"
        byte_range(f["fileUrl"], int(header[2]), int(header[1]), media)
        offset = selected[0][1]
        byte_range(f["fileUrl"], offset, selected[-1][1]+selected[-1][2]-offset, body)
        with media.open("ab") as dest, body.open("rb") as src:
            shutil.copyfileobj(src, dest)
        result = tmp/"excerpt.mp4"
        subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(media),"-ss",str(start-selected[0][0]),
                        "-t",str(duration),"-map","0:v:0","-map","0:a:0","-vf","scale=640:-2,fps=12",
                        "-c:v","libx264","-crf","30","-preset","veryfast","-threads","2","-c:a","aac",
                        "-b:a","64k","-movflags","+faststart",str(result)],check=True)
        measured = float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration",
                                                  "-of","csv=p=0",str(result)]))
        if abs(measured - duration) > 0.15:
            raise ValueError(f"Expected {duration} s, decoded {measured} s")
        result.replace(destination)


if __name__ == "__main__":
    sources = {r["source_id"]:r for r in json.loads((ROOT/"sources.json").read_text())}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_id",choices=sorted(sources))
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    fetch(sources[args.source_id],args.output)
