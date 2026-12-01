"""Generate Russian SRT captions for a local VOD using whisper.cpp."""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("srt", type=Path)
    parser.add_argument("--model", required=True, type=Path, help="Local multilingual GGML model")
    args = parser.parse_args()
    if not shutil.which("whisper-cli"):
        parser.error("Install whisper.cpp and ensure whisper-cli is on PATH")
    if not args.video.is_file() or not args.model.is_file():
        parser.error("Both the source video and the model must exist")
    args.srt.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.srt.parent) as tmp:
        wav=Path(tmp)/"audio.wav"
        subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(args.video),"-vn","-ac","1","-ar","16000","-c:a","pcm_s16le",str(wav)],check=True)
        output=Path(tmp)/"captions"
        subprocess.run(["whisper-cli","-m",str(args.model),"-l","ru","-f",str(wav),"-osrt","-of",str(output)],check=True)
        os.replace(output.with_suffix(".srt"),args.srt)
if __name__=="__main__":
    main()
