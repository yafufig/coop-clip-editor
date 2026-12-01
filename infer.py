"""Prompt-only storyboard inference using an authenticated Codex CLI."""
import argparse
import concurrent.futures
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL = "gpt-6.1-terra"
PROMPT = """Ты монтажёр коротких клипов кооперативных игр. Зритель впервые видит эфир.
Выбери один самодостаточный момент, понятный без знания игры, или reject.
Для ready покажи подводку, наблюдаемое изменение и его итог в клипе длиной 15–30 с.
Крики сами по себе не доказательство. Используй только шесть кадров и реплики данного окна.
Оцени пригодность от 0 до 1. В reason укажи короткую проверяемую причину.
Начало, развязка и конец заданы относительно начала окна. Конец исключающий.
Для reject оставь все три границы null. Ответь JSON, без инструментов и пояснений."""
FIELDS = {"verdict":{"type":"string","enum":["ready","reject"]},"score":{"type":"number"},
          "reason":{"type":"string"}, **{x:{"type":["string","null"]} for x in ("start","payoff","end")}}
SCHEMA = {"type":"object","properties":FIELDS,"required":list(FIELDS),"additionalProperties":False}


def rows(path):
    return [json.loads(s) for s in path.read_text().splitlines() if s.strip()]


def infer(row, mode, neutral, model):
    from PIL import Image
    image_path = ROOT / row["board"]
    duration = row["end_ms"] - row["start_ms"]
    def fmt(ms):
        seconds = round(ms / 1000)
        return str(seconds) if mode == "seconds" else f"[T{seconds:02d}]"
    transcript = []
    for t in row["transcript"]:
        a = t.get("t0_ms", t.get("start_ms"))
        b = t.get("t1_ms", t.get("end_ms"))
        transcript.append([fmt(a), fmt(b), t["text"]])
    instruction = "целые секунды в строке" if mode == "seconds" else "строки вида [T05], [T26]"
    payload = {"duration":fmt(duration),"transcript":transcript}
    prompt = PROMPT + "\nФормат времени — " + instruction + ".\n" + json.dumps(payload,ensure_ascii=False)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        board = tmp / "frames.jpg"
        with Image.open(image_path) as im:
            (Image.new("RGB", im.size, "#707070") if neutral else im.convert("RGB")).save(board,quality=95)
        schema = tmp / "schema.json"
        schema.write_text(json.dumps(SCHEMA))
        out = tmp / "answer.json"
        cmd = ["codex","exec","--ephemeral","--ignore-user-config","--skip-git-repo-check",
               "-s","read-only","-m",model,"-c",'model_reasoning_effort="low"',
               "--output-schema",str(schema),"-o",str(out),"-i",str(board),"-"]
        p = subprocess.run(cmd,cwd=tmp,input=prompt,text=True,capture_output=True,timeout=240)
        if p.returncode:
            raise RuntimeError(p.stderr[-500:])
        ans = json.loads(out.read_text())
    res = dict(window_id=row["window_id"], model=model, verdict=ans["verdict"],
               score=ans["score"], reason=ans["reason"], raw_response=ans,invalid=False)
    for k in ("start","payoff","end"):
        val = ans[k]
        m = re.fullmatch(r"(\d+)" if mode=="seconds" else r"\[T(\d{2})\]", str(val))
        res[k+"_ms"] = int(m[1])*1000 if m else None
    a,p,b = (res[x+"_ms"] for x in ("start","payoff","end"))
    valid = (ans["verdict"]=="reject" and all(ans[x] is None for x in ("start","payoff","end"))) or (
        None not in (a,p,b) and ans["verdict"]=="ready" and 0<=a<=p<b<=duration and 15000<=b-a<=30000)
    res["invalid"] = not (valid and math.isfinite(ans["score"]) and 0<=ans["score"]<=1)
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--windows",type=Path,default=ROOT/"data/windows.jsonl")
    ap.add_argument("--mode",choices=["seconds","tokens"],default="seconds")
    ap.add_argument("--neutral",action="store_true")
    ap.add_argument("--model",default=MODEL)
    ap.add_argument("--jobs",type=int,default=2)
    ap.add_argument("--out",type=Path,required=True)
    opt = ap.parse_args()
    windows = rows(opt.windows)
    opt.out.parent.mkdir(parents=True,exist_ok=True)
    temp = opt.out.with_suffix(".partial")
    with concurrent.futures.ThreadPoolExecutor(max_workers=opt.jobs) as pool, temp.open("w") as f:
        for response in pool.map(lambda w:infer(w,opt.mode,opt.neutral,opt.model), windows):
            f.write(json.dumps(response,ensure_ascii=False)+"\n")
            f.flush()
    temp.replace(opt.out)
