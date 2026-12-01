"""Transcribe local licensed excerpts and extract non-overlapping 60-second windows."""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from prepare import make_board, media_duration, read_captions, window_id


def transcribe(video, target, model, vad):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        temp = Path(temp)
        wav = temp / "input.wav"
        subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(video),"-map","0:a:0","-ar","16000","-ac","1","-c:a","pcm_s16le",str(wav)],check=True)
        args=["whisper-cli","-m",str(model),"-l","ru","-f",str(wav),"-osrt","-of",str(temp/"ru"),
              "--vad","--vad-model",str(vad),"-vmsd","21","-vsd","400","-bs","3","-t","4","-ml","100"]
        subprocess.run(args,check=True)
        (temp/"ru.srt").replace(target)


def build(manifest, dest, model, vad):
    if not model.is_file() or not vad.is_file():
        raise FileNotFoundError("The model and VAD weights must be available locally")
    with model.open("rb") as file:
        model_sha = hashlib.file_digest(file,"sha256").hexdigest()
    with vad.open("rb") as file:
        vad_sha = hashlib.file_digest(file,"sha256").hexdigest()
    sources = json.loads(manifest.read_text())
    boards=dest/"boards"
    boards.mkdir(parents=True,exist_ok=True)
    results=[]
    for src in sources:
        name=src["source_id"]
        video=ROOT/src["path"]
        if not video.is_file() or Path(name).name!=name:
            raise ValueError(f"Unusable media or ID for {name}")
        duration=media_duration(video)
        subtitle=dest/"captions"/f"{name}.srt"
        with video.open("rb") as file:
            key=hashlib.file_digest(file,"sha256").hexdigest()
        receipt=subtitle.with_suffix(".sha256")
        params_file=subtitle.with_suffix(".asr.json")
        settings={"model_sha256":model_sha,"vad_sha256":vad_sha,"language":"ru","beam_size":3,
                  "max_chars":100,"vad_max_speech_s":21,"vad_min_silence_ms":400}
        if not (subtitle.is_file() and receipt.is_file() and receipt.read_text().strip()==key
                and params_file.is_file() and json.loads(params_file.read_text())==settings):
            transcribe(video,subtitle,model,vad)
            receipt.write_text(key+"\n")
            params_file.write_text(json.dumps(settings,indent=2)+"\n")
        cues=read_captions(subtitle.resolve())
        for start in range(0,duration-59999,60000):
            end=start+60000
            wid=window_id(name,start)
            pic=boards/(wid+".png")
            make_board(video,start,end,pic)
            # Whisper segments have a single text stream, without speaker diarization.
            transcript=[dict(t0_ms=max(a,start)-start,t1_ms=min(b,end)-start,text=(sp+": " if sp else "")+line)
                        for a,b,sp,line in cues if a<end and b>start]
            results.append(dict(window_id=wid, source_id=name, group=src["group"], start_ms=start,end_ms=end,
                                original_start_ms=src["origin_ms"]+start,original_end_ms=src["origin_ms"]+end,
                                board=str((dest/"boards"/pic.name).resolve().relative_to(ROOT)),transcript=transcript,
                                split=src.get("split","field"), transcript_origin=("whisper-small-ru-vad" if model_sha=="1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b" else "whisper.cpp-ru-vad")))
    tmp=dest/"windows.tmp"
    tmp.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in results))
    tmp.replace(dest/"windows.jsonl")
    print(f"{len(sources)} sources, {len(results)} full windows")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sources",required=True,type=Path)
    p.add_argument("--dest",type=Path,default=Path(__file__).resolve().parent)
    p.add_argument("--model",required=True,type=Path)
    p.add_argument("--vad-model",required=True,type=Path)
    a=p.parse_args()
    build(a.sources,a.dest,a.model,a.vad_model)
