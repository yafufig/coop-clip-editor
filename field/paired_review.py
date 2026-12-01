"""Generate a local blinded annotation comparison, or decode a reviewer's CSV."""
import argparse
import csv
import hashlib
import json
import math
import os
import re
from pathlib import Path
from urllib.parse import quote

HOME_DIR = Path(__file__).resolve().parent
METRICS = ("decision", "boundaries", "setup", "payoff", "factual_error")


def show_answer(value, duration):
    """Expose the proposed edit, including unstructured prose, without model scores."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {"verdict": "Свободный ответ", "reason": value}
    if not isinstance(value, dict):
        return {"verdict": "Нет ответа", "reason": ""}
    verdict = value.get("verdict")
    view = {"verdict": {"ready": "Взять клип", "reject": "Пропустить окно"}.get(verdict, "Неизвестное решение"),
            "reason": str(value.get("reason") or "")}
    values = [value.get(k) for k in ("start_ms", "payoff_ms", "end_ms")]
    if any(v is not None for v in values):
        view["times"] = " / ".join(f"{v / 1000:g}" if type(v) in (float, int) and math.isfinite(v) else "?" for v in values)
        if all(type(v) is int for v in values):
            a, p, b = values
            if verdict == "ready" and 0 <= a <= p < b <= duration and 15000 <= b - a <= 30000:
                view["clip"] = [a, b]
    return view


def digest(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def build(args):
    rows = [json.loads(line) for line in args.pairs.read_text().splitlines() if line.strip()]
    ids = [row["window_id"] for row in rows]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Provide at least one pair and unique window IDs")
    order = sorted(rows, key=lambda r: digest(args.seed, "screen", r["window_id"]))
    swapped = set(sorted(ids, key=lambda i: digest(args.seed, "sides", i))[: len(ids) // 2])
    stimuli, key = [], {}
    for row in order:
        wid = row["window_id"]
        media_name = row["source_id"]
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", media_name):
            raise ValueError(f"Invalid source ID for {wid}")
        video = args.media_dir / (media_name + ".mp4")
        if not video.is_file():
            raise FileNotFoundError(video)
        start = row["start_ms"]
        duration = row.get("end_ms", start + 60000) - start
        if start < 0 or duration <= 0:
            raise ValueError(f"Invalid window duration for {wid}")
        options = [show_answer(row[f], duration) for f in ("completion", "enhanced_completion")]
        if wid in swapped:
            options.reverse()
        blind_id = digest(args.seed, "row", wid)[:20]
        stimuli.append(dict(id=blind_id, video=quote(os.path.relpath(video, args.html.parent)),
                            start=start, duration=duration, options=options))
        key[blind_id] = dict(window_id=wid, A="adapted" if wid in swapped else "original",
                             B="original" if wid in swapped else "adapted")
    packet = digest(args.seed, stimuli)
    payload = json.dumps({"packet": packet, "items": stimuli}, ensure_ascii=False).replace("<", "\\u003c")
    for f in [args.html, args.key]:
        f.parent.mkdir(parents=True, exist_ok=True)
    args.html.write_text(PAGE.replace("PAYLOAD_JSON", payload))
    args.key.write_text(json.dumps({"packet": packet, "rows": key}, indent=2))
    print(f"{len(stimuli)} blinded pairs")


def decode(args):
    key = json.loads(args.key.read_text())
    seen, results = set(), []
    with args.csv.open(newline="", encoding="utf-8-sig") as file:
        for entry in csv.DictReader(file):
            bid, side = entry["id"], entry["side"]
            if entry["packet"] != key["packet"] or (bid, side) in seen or side not in ("A", "B"):
                raise ValueError("Wrong packet or duplicate review")
            seen.add((bid, side))
            row = key["rows"][bid]
            result = {"window_id": row["window_id"], "version": row[side]}
            for metric in METRICS:
                val = entry[metric]
                if val not in ("yes", "no", "na", ""):
                    raise ValueError(f"Unknown value for {metric}")
                result[metric] = val
            result["note"] = entry["note"]
            results.append(result)
    if len(results) != 2 * len(key["rows"]):
        raise ValueError("CSV missing review rows")
    with args.output.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=results[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)


PAGE = r'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Слепая оценка монтажа</title>
<style>
*{box-sizing:border-box}body{max-width:980px;margin:2rem auto;padding:0 1rem;background:#f8f6f2;color:#272b31;font:16px/1.5 system-ui,sans-serif}
h1,h2{line-height:1.15}nav,.toolbar{display:flex;align-items:center;gap:.8rem;flex-wrap:wrap}video{display:block;width:100%;max-height:46vh;background:#182028;margin:.8rem 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:1rem}article{padding:1rem;border:1px solid #cbc9c4;background:white;border-radius:.5rem}h2{margin-top:0}button,select,textarea{font:inherit}button{padding:.35rem .7rem;cursor:pointer}label{display:flex;justify-content:space-between;align-items:center;gap:.7em;margin:.55em 0}textarea{width:100%;resize:vertical}#position{font-variant-numeric:tabular-nums}p{margin:.65em 0}.reason{white-space:pre-wrap;overflow-wrap:anywhere}button:disabled{cursor:default}
</style><main><h1>Слепая оценка монтажа</h1>
<p>Посмотрите минуту целиком. Оцените оба предложения независимо. Для отказа от клипа отметьте уместность решения и проверьте обоснование. Для неприменимых вопросов выберите «Н/П».</p>
<nav><button id="prev">Назад</button><strong id="position"></strong><button id="next">Дальше</button><button id="export">Скачать оценки CSV</button></nav>
<video id="video" controls preload="metadata"></video>
<div class="toolbar"><button id="whole">Смотреть окно целиком</button><span id="status" role="status"></span></div>
<section id="cards" class="grid"></section></main>
<script id="data" type="application/json">PAYLOAD_JSON</script>
<script>
"use strict";
const {packet,items}=JSON.parse(document.getElementById("data").textContent);
const byId=id=>document.getElementById(id);
const video=byId("video"), storageKey="clip-review-"+packet;
const metrics={decision:"Верно выбрано взять или пропустить?",boundaries:"Границы можно оставить?",setup:"Подводка сохранена?",payoff:"Развязка сохранена?",factual_error:"Есть фактическая ошибка?"};
let index=0, stop=0, answers={};
try{answers=JSON.parse(localStorage.getItem(storageKey)||"{}")||{};}catch{}
function setStatus(text){byId("status").textContent=text;}
function save(key,field,value){(answers[key] ||= {})[field]=value;try{localStorage.setItem(storageKey,JSON.stringify(answers));setStatus("Оценка сохранена в браузере");}catch{setStatus("Оценка в памяти. Скачайте CSV до закрытия страницы.");}}
function el(tag,txt){const node=document.createElement(tag);if(txt!==undefined)node.textContent=txt;return node;}
function range(a,b){const item=items[index];video.currentTime=(item.start+a)/1000;stop=(item.start+b)/1000;video.play().catch(()=>setStatus("Проверьте доступность локального видео"));}
video.addEventListener("timeupdate",()=>{if(stop && video.currentTime>=stop){video.pause();stop=0;}});
byId("whole").onclick=()=>range(0,items[index].duration);
function draw(){
 const item=items[index];video.pause();stop=(item.start+item.duration)/1000;video.onloadedmetadata=()=>{video.currentTime=item.start/1000;};
 video.src=item.video;byId("prev").disabled=index===0;byId("next").disabled=index===items.length-1;
 byId("position").textContent="Окно "+(index+1)+" из "+items.length;setStatus("");const cards=byId("cards");cards.replaceChildren();
 item.options.forEach((op,j)=>{const side=j?"B":"A",key=item.id+"_"+side,card=el("article");card.append(el("h2","Вариант "+side),el("strong",op.verdict));
 const reason=el("p",op.reason);reason.className="reason";card.append(reason);
 if(op.times)card.append(el("p","Начало / развязка / конец, с · "+op.times));
 if(op.clip){const button=el("button","Проиграть предложение");button.onclick=()=>range(...op.clip);card.append(button);}
 for(const [field,title] of Object.entries(metrics)){const label=el("label",title),sel=el("select");
 for(const [v,t] of [["","—"],["yes","Да"],["no","Нет"],["na","Н/П"]]){const opt=el("option",t);opt.value=v;sel.append(opt);}
 sel.value=answers[key]?.[field]||"";sel.onchange=()=>save(key,field,sel.value);label.append(sel);card.append(label);}
 const note=el("textarea");note.setAttribute("aria-label","Комментарий для "+side);note.placeholder="Что пришлось бы исправить?";note.value=answers[key]?.note||"";note.oninput=()=>save(key,"note",note.value);card.append(note);cards.append(card);});
}
byId("prev").onclick=()=>{if(index>0){index--;draw();}};byId("next").onclick=()=>{if(index<items.length-1){index++;draw();}};
byId("export").onclick=()=>{const fields=Object.keys(metrics);const lines=[["packet","id","side",...fields,"note"]];
 for(const item of items)for(const side of ["A","B"]){const row=answers[item.id+"_"+side]||{};lines.push([packet,item.id,side,...fields.map(f=>row[f]||""),row.note||""]);}
 const csv=lines.map(r=>r.map(s=>'"'+String(s).replaceAll('"','""')+'"').join(",")).join("\r\n");
 const u=URL.createObjectURL(new Blob(["\uFEFF",csv],{type:"text/csv;charset=utf-8"}));const a=el("a");a.href=u;a.download="blind-ratings.csv";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);};draw();</script></html>'''


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    b = commands.add_parser("build")
    b.add_argument("pairs", type=Path)
    b.add_argument("html", type=Path)
    b.add_argument("key", type=Path)
    b.add_argument("--media-dir", type=Path, default=HOME_DIR / "speech/media")
    b.add_argument("--seed", default="coop-pilot-v1")
    d = commands.add_parser("decode")
    d.add_argument("csv", type=Path)
    d.add_argument("key", type=Path)
    d.add_argument("output", type=Path)
    args = cli.parse_args()
    (build if args.action == "build" else decode)(args)
