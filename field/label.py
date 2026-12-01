"""Generate machine-proposed cuts from 24 frames and timed captions; emit a portable pilot."""
import argparse
import base64
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import infer

ROOT=infer.ROOT
INSTRUCTION=("Оцени, есть ли самодостаточный момент для короткого клипа. Ответь JSON с verdict "
             "ready/reject, score от 0 до 1, start_ms, payoff_ms, end_ms и reason на русском. "
             "Для ready длительность 15–30 секунд, время от начала окна. Для reject границы null.")
def dense_board(src,window,path):
    length=(window["end_ms"]-window["start_ms"])/1000
    start=window["start_ms"]/1000
    w,h=256,144
    cmd=["ffmpeg","-v","error","-ss",str(start),"-i",str(src),"-t",str(length),"-vf",
         f"fps=24/{length},scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
         "-frames:v","24","-pix_fmt","rgb24","-threads","1","-f","rawvideo","-"]
    raw=subprocess.check_output(cmd)
    if len(raw)!=24*w*h*3:
        raise ValueError(f"{window['window_id']} produced {len(raw)//(w*h*3)} panels")
    board=Image.new("RGB",(w*4,(h+18)*6),"#17202a")
    pen=ImageDraw.Draw(board)
    for i in range(24):
        x,y=(i%4)*w,(i//4)*(h+18)
        board.paste(Image.frombytes("RGB",(w,h),raw[i*w*h*3:(i+1)*w*h*3]),(x,y))
        pen.text((x+4,y+h+1),f"{(i+.5)*length/24:.1f} s",fill="white")
    board.save(path)
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources",type=Path)
    parser.add_argument("windows",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--jobs",type=int,default=3)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    sources={s["source_id"]:s for s in json.loads(args.sources.read_text())}
    windows=infer.rows(args.windows)
    infer.PROMPT=infer.PROMPT.replace("шесть кадров","24 последовательных кадра")+(
        "\nРубрика: короткий понятный эпизод допускает зрительное событие, неожиданную реакцию или диалог "
        "с собственной развязкой. Прогулка, одиночная смена плана или объяснение без исхода сами по себе "
        "слабы. Выбирай только в пределах окна. Учитывай ошибки распознавания речи.")
    def label(w):
        s=sources[w['source_id']]
        with tempfile.TemporaryDirectory() as tmp:
            board=Path(tmp)/"dense.png"
            dense_board(ROOT/s["path"],w,board)
            answer=infer.infer(dict(w,board=str(board)),"seconds",False,infer.MODEL)
        return answer
    with ThreadPoolExecutor(args.jobs) as pool:
        labels=list(pool.map(label,windows))
    def save(name,items):
        path=args.output/name
        tmp=path.with_suffix(".partial")
        tmp.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in items))
        tmp.replace(path)
    save("teacher.jsonl",labels)
    records=[]
    for w,l in zip(windows,labels):
        if l["invalid"]:continue
        s=sources[w["source_id"]]
        output={k:l[k] for k in ("verdict","start_ms","payoff_ms","end_ms","score","reason")}
        b=io.BytesIO()
        with Image.open(ROOT/w['board']) as im:im.convert("RGB").save(b,format="JPEG",quality=84)
        jpeg=b.getvalue()
        records.append(dict(window_id=w["window_id"],source_id=w["source_id"],group=s["group"],
                            start_ms=w["start_ms"],end_ms=w["end_ms"],annotation_origin="machine_proposal_24_frames",
                            split=s.get("split","external"),original_start_ms=w.get("original_start_ms",w["start_ms"]),
                            original_end_ms=w.get("original_end_ms",w["end_ms"]),
                            prompt=INSTRUCTION+"\nРасшифровка: "+json.dumps(w["transcript"],ensure_ascii=False),
                            completion=json.dumps(output,ensure_ascii=False),image="data:image/jpeg;base64,"+base64.b64encode(jpeg).decode(),
                            board_sha256=hashlib.sha256(jpeg).hexdigest()))
    save("original.jsonl",records)
    print(f"{len(windows)} windows, {len(records)} schema-valid, {sum(l['verdict']=='ready' and not l['invalid'] for l in labels)} proposed clips")
if __name__=="__main__":
    main()
