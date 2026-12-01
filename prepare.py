#!/usr/bin/env python3
"""Build a synthetic Russian co-op pilot or prepare timestamped boards from local videos."""

import argparse
from array import array
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import math
from pathlib import Path
import random
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import wave

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
WIDTH, HEIGHT, FPS = 640, 360, 8
EPISODE_SECONDS = 60
ACTION_SECONDS = 16
RATE = 22050
FRAME_SIZE = (256, 144)
BOARD_FRAMES = 6

# In each episode A and B have an observable action, intent and outcome.
# Readiness labels belong in the annotation file and are never drawn on video.
MISSIONS = [
    [
        ("gate", "ready", 8.8, "Я держу кнопку. Беги к двери, пока она открыта!", "Успел! Стой, я сейчас открою тебе с другой стороны."),
        ("relay", "revise", 10.1, "Там должен быть рычаг. Проверь справа за ящиками.", "Нашёл, опять тут. Дальше ты уже знаешь."),
        ("wait", "reject", 9.5, "Слышишь меня? Я пока на платформе постою.", "Да, слышу. Подожди ещё пару секунд."),
        ("drop", "ready", 9.2, "Лови меня внизу, только не отпускай трос!", "Ой, ты отцепил трос! Я прямо в яму улетел."),
        ("cross", "ready", 8.5, "Я загоню шар в угол, ты оттуда бей по цели.", "В точку! Мы одним ударом открыли оба прохода."),
        ("wait", "reject", 10.4, "Какая тут кнопка для карты? Я забыл.", "Открой потом, я сейчас настройки проверяю."),
        ("wrong", "ready", 8.1, "Поверни синий вентиль. Синий, справа от тебя!", "Зачем ты нажал красный? Теперь нам обоим бежать!"),
        ("gate", "revise", 12.2, "Кажется, тот же обход сработает, как в прошлом раунде.", "Дверь открылась. Убери нижний ящик, пожалуйста."),
        ("relay", "ready", 8.9, "Я кидаю блок через мост, готовься ловить!", "Поймал. Опускаю его на кнопку, ворота открылись."),
        ("wait", "reject", 10.3, "Подожди здесь, пока я меняю настройки.", "Стою. Около кнопки всё по-старому."),
        ("wrong", "ready", 8.2, "Я под турникетом. Поворачивай его ко мне.", "Ой, вращаю не туда. Беги к боковому выходу!"),
        ("cross", "revise", 11.6, "Давай как с этим заданием позавчера.", "Ну, почти. Осталось повторить знакомую часть."),
    ],
    [
        ("drop", "ready", 8.4, "Я подложу платформу, падай прямо на неё.", "Ты поймал меня на самом краю! Сантиметра не хватило бы."),
        ("wait", "reject", 10.1, "Оставь фонарь здесь, я пока свернусь ненадолго.", "Ладно. Я просто похожу и подожду."),
        ("wrong", "revise", 11.6, "Только не как в прошлый раз. Помнишь, под какой цвет?", "А, понятно, это снова он. Тогда дальше сам."),
        ("relay", "ready", 8.6, "Теперь передай батарею через нижнее окно, кидай!", "Есть! Поймала на лету и сразу запитала дверь!"),
        ("cross", "ready", 9.6, "Прыгаем одновременно или эта плита нас сбросит.", "Три, два, раз. Получилось, плита вообще не упала!"),
        ("wait", "reject", 9.1, "Я тут собираю мелочь. К тебе пока идти?", "Не надо, стой рядом с фонарём и жди."),
        ("gate", "revise", 11.5, "Бери запасной ключ, про который я тебе вчера говорил.", "Открылось. Это тот выход, который нам нужен?"),
        ("wrong", "ready", 8.9, "Выключи левый луч, я уже стою под правым.", "Ты собственный выключил! Прыгай ко мне, быстро!"),
    ],
    [
        ("cross", "ready", 8.4, "Стой на синей дорожке. Я подтолкну шар к тебе.", "Он от стены отскочил и попал точно в цель!"),
        ("wait", "reject", 9.4, "Я на безопасной клетке. Ты ещё в меню?", "Да. Сейчас поменяю громкость и вернусь."),
        ("gate", "ready", 8.3, "Сама не успею, закрой дверь после меня!", "Я успел подставить ящик, нас обоих пропустило."),
        ("relay", "revise", 11.8, "Подай мне именно ту штуку, из начала уровня.", "Вот держи. Я пока повторю, что мы там делали."),
        ("drop", "ready", 8.8, "Держи мост до конца. Я вижу финиш прямо передо мной.", "А ты сам провалился, пока держал для меня мост!"),
        ("wrong", "ready", 9.0, "Наступи на синюю плиту, красная выключает свет.", "Ну всё, света нет! Ой, я на красную встал."),
        ("wait", "reject", 10.6, "Пройду вокруг и проверю, нет ли тупика.", "Пока ничего. Давай немного подождём здесь."),
        ("cross", "revise", 11.9, "Это же финт, как с прошлой картой? Пробую туда же.", "Да, почти. Подержи, я перенастрою вторую часть."),
    ],
]

PALETTES = [
    {"name": "МАЯК", "back": "#111827", "panel": "#182338", "grid": "#233450", "floor": "#354764", "a": "#71daf1", "b": "#ffb46f", "goal": "#ffe589"},
    {"name": "ШАХТА", "back": "#1d1327", "panel": "#2b1d38", "grid": "#3c294b", "floor": "#503359", "a": "#92e8bd", "b": "#f8a0bd", "goal": "#eac4fc"},
    {"name": "РЕЛЕ", "back": "#112421", "panel": "#182f2c", "grid": "#26423d", "floor": "#355c55", "a": "#a7ddff", "b": "#efa573", "goal": "#cbf183"},
]


def command(argv, **kwargs):
    return subprocess.run(argv, check=True, **kwargs)


def project_path(path):
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def as_project_path(path):
    return Path(path).resolve().relative_to(ROOT).as_posix()


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def display_font(size):
    for path in ("/System/Library/Fonts/Supplemental/Arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


FONTS = {size: display_font(size) for size in (12, 14, 16, 20, 25, 30)}


def stamp(ms, sep=","):
    ms = round(ms)
    hours, ms = divmod(ms, 3_600_000)
    mins, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{mins:02}:{secs:02}{sep}{ms:03}"


def utterances(scene):
    _, _, payoff, first, second = scene
    return [(1.0, first, "Игрок 1", 183), (payoff + 0.2, second, "Игрок 2", 197)]


def interpolate(a, b, t):
    return a + (b - a) * max(0.0, min(1.0, t))


def sprite(draw, x, y, color, player, facing):
    draw.ellipse((x - 16, y + 9, x + 17, y + 17), fill="#101620")
    draw.rounded_rectangle((x - 12, y - 22, x + 12, y + 10), radius=7, fill=color)
    draw.rounded_rectangle((x - 8, y - 18, x + 8, y - 5), radius=4, fill="#192235")
    eyes = [-2, 4] if facing > 0 else [-4, 2]
    for dx in eyes:
        draw.rectangle((x + dx, y - 14, x + dx + 2, y - 11), fill="#f3f9ff")
    draw.text((x, y + 25), f"P{player}", fill=color, anchor="mm", font=FONTS[12])


def game_backdrop(palette, source, episode):
    image = Image.new("RGB", (WIDTH, HEIGHT), palette["back"])
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((18, 60, 622, 307), 10, fill=palette["panel"], outline=palette["floor"])
    for x in range(37, 622, 29):
        draw.line((x, 65, x, 303), fill=palette["grid"])
    for y in range(76, 307, 26):
        draw.line((19, y, 622, y), fill=palette["grid"])

    rng = random.Random((source + 1) * 157 + episode * 37)
    for _ in range(18):
        x, y = rng.randrange(38, 600), rng.randrange(82, 205)
        draw.rectangle((x, y, x + 2, y + 2), fill=palette["floor"])

    # Every fixture uses a different original arena silhouette.
    slope = (episode % 3) * 7
    draw.rounded_rectangle((48, 254, 288, 274), 3, fill=palette["floor"])
    draw.rounded_rectangle((350, 254, 594, 274), 3, fill=palette["floor"])
    if source == 1:
        draw.rectangle((145, 197 + slope, 265, 205 + slope), fill=palette["floor"])
        draw.rectangle((379, 201 - slope, 465, 208 - slope), fill=palette["floor"])
    elif source == 2:
        draw.polygon(((60, 254), (109, 223), (148, 223), (148, 254)), fill=palette["floor"])
        draw.polygon(((491, 254), (491, 223), (555, 223), (594, 254)), fill=palette["floor"])
    else:
        draw.rectangle((107, 175 + slope, 186, 183 + slope), fill=palette["floor"])
        draw.rectangle((447, 185 - slope, 521, 193 - slope), fill=palette["floor"])
    draw.text((21, 19), "ПУЛЬС СТАНЦИИ", fill="#f3f6fb", font=FONTS[20])
    draw.text((620, 25), f'{palette["name"]}   /   {episode + 1:02}', anchor="rm", fill="#aebdcf", font=FONTS[14])
    draw.text((21, 333), "КОМАНДА", fill="#aebdcf", font=FONTS[12], anchor="lm")
    draw.ellipse((97, 328, 107, 338), fill=palette["a"])
    draw.ellipse((116, 328, 126, 338), fill=palette["b"])
    return image


def action_offset(episode, source):
    return 17 + (episode * 7 + source * 4) % 17


def game_frame(base, palette, clock, offset, scene, seed):
    pattern, _, payoff, _, _ = scene
    t = max(0, min(ACTION_SECONDS, clock - offset))
    image = base.copy()
    draw = ImageDraw.Draw(image)
    progress = max(0, min(1, (t - 1.8) / (payoff - 1.8)))
    after = max(0, t - payoff)
    ax = interpolate(97, 258, progress)
    bx = interpolate(522, 385, progress)
    ay = 238 - max(0, math.sin(t * 3.3) - 0.45) * 15 * (progress < 1)
    by = 240 - max(0, math.sin(t * 2.8 + 1) - 0.45) * 13 * (progress < 1)
    light = palette["goal"]
    lit = after > 0 and pattern not in {"wait", "wrong"}
    bridge = pattern != "drop" or after == 0
    if bridge:
        draw.rounded_rectangle((287, 255, 350, 267), 2, fill=palette["floor"])

    if pattern == "gate":
        gate_top = interpolate(248, 172, after * 1.15)
        draw.rounded_rectangle((305, 153, 336, gate_top), 3, fill=light if lit else palette["floor"])
        draw.rounded_rectangle((231, 245, 273, 254), 2, fill=light if lit else palette["floor"])
        bx = interpolate(bx, 180, after / 3.4)
    elif pattern == "drop":
        ax = interpolate(ax, 321, after * 1.3)
        caught = seed == 83
        if caught:
            ax = interpolate(ax, 399, max(0, after - 0.9) * 0.9)
        ay += math.sin(max(0, min(after * 1.9, math.pi))) * 44
        if after > 0 and not caught:
            ay += min(50, after * 12)
        draw.line((ax, ay - 20, bx, by - 15), fill=light if after < 0.07 else palette["grid"], width=2)
    elif pattern in {"relay", "cross"}:
        ball_x = interpolate(ax + 18, bx - 18, (t - payoff + 0.85) / 1.45)
        air = math.sin(max(0, min((t - payoff + 0.85) / 1.45, 1)) * math.pi) * (63 if pattern == "relay" else 19)
        draw.ellipse((ball_x - 8, 217 - air, ball_x + 8, 233 - air), fill=light)
        draw.rounded_rectangle((390, 246, 428, 253), 3, fill=light if lit else palette["floor"])
        if pattern == "cross":
            ax = interpolate(ax, 366, after / 2.1)
    elif pattern == "wrong":
        fail_at = 0.15 < after < 2.7
        draw.line((278, 76, 278, 225), fill="#f57276" if fail_at else palette["floor"], width=4)
        draw.rounded_rectangle((236, 246, 273, 254), 2, fill="#ff827e" if fail_at else palette["a"])
        draw.rounded_rectangle((371, 246, 410, 254), 2, fill=palette["b"])
        ax = interpolate(ax, 113, after / 2.4)
        bx = interpolate(bx, 503, after / 2.4)
    else:
        ax = 128 + math.sin(t * 0.9) * 23
        bx = 480 + math.cos(t) * 24

    if 0 < after < 2.8 and pattern != "wait":
        rng = random.Random(seed)
        for _ in range(22):
            angle = rng.uniform(math.pi, 2 * math.pi)
            speed = rng.uniform(8, 51)
            x = 323 + math.cos(angle) * after * speed
            y = 228 + math.sin(angle) * after * speed + after * after * 4
            radius = max(1, int(4 - after * 1.2))
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=light if lit else "#f57276")

    if not 0 < clock - offset < ACTION_SECONDS:
        flicker = 2 if int(clock * 2) % 2 else 4
        draw.ellipse((54, 74, 54 + flicker, 74 + flicker), fill=palette["a"])
        draw.ellipse((582, 74, 582 + flicker, 74 + flicker), fill=palette["b"])
        ax += math.sin(clock * 3) * 3
        bx += math.cos(clock * 2) * 3

    sprite(draw, ax, ay, palette["a"], 1, 1)
    sprite(draw, bx, by, palette["b"], 2, -1)

    draw.rectangle((495, 331, 582, 335), fill=palette["floor"])
    draw.rectangle((495, 331, 495 + 87 * clock / EPISODE_SECONDS, 335), fill=light)
    draw.text((621, 334), f"{clock:04.1f}", anchor="rm", fill="#aebdcf", font=FONTS[14])
    return image


class Speech:
    def __init__(self):
        try:
            import espeakng_loader
        except ImportError as exc:
            raise SystemExit("Install espeakng-loader to regenerate fixture speech.") from exc

        self.lib = ctypes.CDLL(espeakng_loader.get_library_path())
        self.samples = array("h")
        self.lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        data_parent = Path(espeakng_loader.get_data_path()).parent
        rate = self.lib.espeak_Initialize(2, 0, str(data_parent).encode(), 0x8000)
        if rate != RATE:
            raise RuntimeError(f"Unexpected eSpeak sample rate: {rate}")

        callback_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)
        self.callback = callback_type(self.collect)
        self.lib.espeak_SetSynthCallback.argtypes = [callback_type]
        self.lib.espeak_SetSynthCallback.restype = None
        self.lib.espeak_SetSynthCallback(self.callback)
        self.lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        self.lib.espeak_SetParameter.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        self.lib.espeak_Synth.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
        ]

    def collect(self, buffer, count, _events):
        if buffer and count > 0:
            self.samples.frombytes(ctypes.string_at(buffer, count * 2))
        return 0

    def render(self, line, pace, speaker):
        self.samples = array("h")
        voice = b"ru+m3" if speaker == "Игрок 1" else b"ru+f2"
        if self.lib.espeak_SetVoiceByName(voice) != 0:
            raise RuntimeError("The synthesizer needs the bundled Russian voice.")
        self.lib.espeak_SetParameter(1, pace, 0)
        text = line.encode("utf-8")
        error = self.lib.espeak_Synth(text, len(text) + 1, 0, 1, 0, 1, None, None)
        if error or not self.samples or max(abs(value) for value in self.samples) < 80:
            raise RuntimeError("eSpeak returned no audible speech.")
        return self.samples


def add_effect(samples, offset, frequency, duration, volume):
    start = int(offset * RATE)
    for index in range(min(int(duration * RATE), len(samples) - start)):
        t = index / RATE
        decay = (1 - t / duration) ** 2
        samples[start + index] += int(volume * decay * math.sin(2 * math.pi * frequency * t))


def write_audio_captions(temp, stories, source, speech):
    samples = array("i", [0]) * (RATE * EPISODE_SECONDS * len(stories))
    captions = []
    for episode, scene in enumerate(stories):
        base = episode * EPISODE_SECONDS + action_offset(episode, source)
        for offset, line, name, pace in utterances(scene):
            pcm = speech.render(line, pace, name)
            seconds = base + offset
            start = round(seconds * RATE)
            for index, value in enumerate(pcm):
                samples[start + index] += int(value * 0.81)
            start_ms = seconds * 1000
            end_ms = start_ms + 1000 * len(pcm) / RATE
            captions.append(f"{len(captions) + 1}\n{stamp(start_ms)} --> {stamp(end_ms)}\n{name}: {line}\n\n")

        pattern, _, payoff, _, _ = scene
        for offset in (2.1, 3.0, 3.9, 4.8, 5.7):
            add_effect(samples, base + offset, 155 + episode * 6, 0.065, 1900)
        if pattern != "wait":
            frequencies = (143, 107) if pattern in {"wrong", "drop"} else (364, 528, 668)
            for k, frequency in enumerate(frequencies):
                add_effect(samples, base + payoff + k * 0.08, frequency, 0.21, 4400)
    audio = temp / "audio.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(array("h", (max(-32768, min(32767, sample)) for sample in samples)).tobytes())
    return audio, "".join(captions)


def create_source(stories, index, speech):
    source_id = f"synthetic_coop_{index + 1:02}"
    take = ROOT / "fixtures" / f"{source_id}.mp4"
    subtitle = take.with_suffix(".srt")
    palette = PALETTES[index]
    take.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="clip-fixture-") as dirname:
        temp = Path(dirname)
        audio, captions = write_audio_captions(temp, stories, index, speech)
        subtitle.write_text(captions, encoding="utf-8")
        final = temp / "video.mp4"
        args = [
            "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0",
            "-i", str(audio), "-i", str(subtitle), "-map", "0:v:0", "-map", "1:a:0", "-map", "2:s:0",
            "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "80k", "-c:s", "mov_text",
            "-disposition:s:0", "0", "-metadata:s:s:0", "language=rus", "-movflags", "+faststart",
            str(final),
        ]
        with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
            for episode, scene in enumerate(stories):
                backdrop = game_backdrop(palette, index, episode)
                offset = action_offset(episode, index)
                for frame in range(EPISODE_SECONDS * FPS):
                    image = game_frame(backdrop, palette, frame / FPS, offset, scene, index * 83 + episode * 13)
                    encoder.stdin.write(image.tobytes())
            encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError(f"Encoding failed for {source_id}")
        shutil.move(final, take)

    split = ("train", "dev", "test")[index]
    return {
        "source_id": source_id,
        "path": as_project_path(take),
        "group": source_id,
        "split": split,
        "captions": as_project_path(subtitle),
        "origin": "original_scripted_synthetic",
    }


def create_fixtures():
    speech = Speech()
    data_dir = ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    sources = []
    labels = []
    for index, stories in enumerate(MISSIONS):
        source = create_source(stories, index, speech)
        source_id = source["source_id"]
        sources.append(source)
        print(f"Rendered {source_id}", flush=True)
        for episode, (pattern, label, payoff, _, reaction) in enumerate(stories):
            start_ms = episode * EPISODE_SECONDS * 1000
            offset_ms = action_offset(episode, index) * 1000
            ready = label == "ready"
            reason = {
                "ready": f"В окне слышно задачу, видно её развязку. Реакция напарника: «{reaction}»",
                "revise": "Игроки ссылаются на предыдущую ситуацию, поэтому развязка требует контекста.",
                "reject": "Игроки ждут или обсуждают настройки. Самостоятельной развязки в окне нет.",
            }[label]
            labels.append(
                {
                    "window_id": window_id(source_id, start_ms),
                    "source_id": source_id,
                    "group": source["group"],
                    "split": source["split"],
                    "verdict": "ready" if ready else "reject",
                    "score": {"ready": 0.9, "revise": 0.35, "reject": 0.08}[label],
                    "start_ms": offset_ms + 600 if ready else None,
                    "payoff_ms": offset_ms + round(payoff * 1000) if ready else None,
                    "end_ms": offset_ms + 16_200 if ready else None,
                    "reason": reason,
                    "editor_label": label,
                    "event": pattern,
                    "annotation_origin": "scripted_fixture_labels",
                }
            )
    (data_dir / "sources.json").write_text(json.dumps(sources, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pilots = [row for row in labels if row["split"] != "test"]
    write_jsonl(data_dir / "references.jsonl", labels)
    write_jsonl(data_dir / "pilot_labels.jsonl", pilots)
    print(f"{len(sources)} sources, {len(pilots)} training/development rows, {len(labels) - len(pilots)} held-out rows")


def media_duration(path):
    result = command(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    return round(float(result.stdout.strip()) * 1000)


SRT_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})")


def millisecond_parts(parts):
    hours, mins, secs, millis = (int(value) for value in parts)
    return 3_600_000 * hours + 60_000 * mins + 1000 * secs + millis


def read_captions(path):
    if path is None:
        return []
    content = project_path(path).read_text(encoding="utf-8-sig")
    out = []
    for block in re.split(r"\n\s*\n", content.strip()):
        match = SRT_TIME.search(block)
        if not match:
            continue
        text = block[match.end():].strip().splitlines()
        values = match.groups()
        line = " ".join(text)
        speaker, sep, spoken = line.partition(": ")
        if not sep or len(speaker) > 24:
            speaker, spoken = "", line
        out.append((millisecond_parts(values[:4]), millisecond_parts(values[4:]), speaker, spoken))
    return out


def read_frame(video, time_ms):
    width, height = FRAME_SIZE
    rendering = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
    result = command(
        ["ffmpeg", "-v", "error", "-ss", f"{time_ms / 1000:.3f}", "-threads", "1", "-i", str(video),
         "-map", "0:v:0", "-frames:v", "1", "-vf", rendering, "-pix_fmt", "rgb24",
         "-threads", "1", "-f", "rawvideo", "pipe:1"],
        capture_output=True,
    )
    if len(result.stdout) != width * height * 3:
        raise ValueError(f"No video frame in {video} at {time_ms} ms")
    return Image.frombytes("RGB", FRAME_SIZE, result.stdout)


def make_board(video, start, end, board):
    width, height = FRAME_SIZE
    gutter, time_cell = 8, 21
    canvas = Image.new("RGB", (gutter + 3 * (width + gutter), gutter + 2 * (height + time_cell + gutter)), "#151d29")
    draw = ImageDraw.Draw(canvas)
    for index in range(BOARD_FRAMES):
        instant = start + int((end - start) * (index + 0.5) / BOARD_FRAMES)
        try:
            frame = read_frame(video, instant)
        except ValueError:
            frame = read_frame(video, max(start, instant - 250))
        col, row = index % 3, index // 3
        x = gutter + col * (width + gutter)
        y = gutter + row * (height + time_cell + gutter)
        canvas.paste(frame, (x, y))
        offset_seconds = (instant - start) / 1000
        draw.text((x + 3, y + height + 5), f"{offset_seconds:05.2f}s", fill="#e1e9f6", font=FONTS[12])
    canvas.save(board, optimize=True)


def window_id(source_id, start_ms):
    return f"{source_id}_{start_ms:06}"


def iter_windows(duration, window_ms, stride_ms, minimum_ms):
    for start in range(0, duration, stride_ms):
        end = min(start + window_ms, duration)
        if end - start >= minimum_ms:
            yield start, end
        if end == duration:
            break


def prepare_windows(sources_file, output, boards_dir, window_seconds, stride_seconds, minimum_seconds, jobs):
    sources = json.loads(sources_file.read_text(encoding="utf-8"))
    boards_dir.mkdir(parents=True, exist_ok=True)
    plans = []
    source_ids = set()
    for source in sources:
        name = source["source_id"]
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", name) or name in source_ids:
            raise ValueError(f"Invalid or duplicate source_id: {name}")
        source_ids.add(name)
        video = project_path(source["path"])
        duration = media_duration(video)
        captions = read_captions(source.get("captions"))
        for start, end in iter_windows(duration, window_seconds * 1000, stride_seconds * 1000, minimum_seconds * 1000):
            key = window_id(name, start)
            board = boards_dir / f"{key}.png"
            row = {
                "window_id": key,
                "source_id": name,
                "group": source["group"],
                "start_ms": start,
                "end_ms": end,
                "transcript": [
                    {"t0_ms": max(start, a) - start, "t1_ms": min(end, b) - start, "speaker": speaker, "text": line}
                    for a, b, speaker, line in captions if a < end and b > start
                ],
                "board": as_project_path(board),
            }
            row["transcript_text"] = " ".join(
                f"[{line['t0_ms'] / 1000:.2f}s] {line['speaker']}: {line['text']}" if line["speaker"]
                else f"[{line['t0_ms'] / 1000:.2f}s] {line['text']}"
                for line in row["transcript"]
            )
            if "split" in source:
                row["split"] = source["split"]
            plans.append((row, video, board))

    def render(item):
        row, video, board = item
        make_board(video, row["start_ms"], row["end_ms"], board)
        return row

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        rows = list(pool.map(render, plans))
    write_jsonl(output, rows)
    print(f"Prepared {len(rows)} windows for {len(sources)} sources at {output.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fixtures", help="Render the three original, scripted game captures")
    prepare = commands.add_parser("prepare", help="Cut continuous local media into captioned six-frame boards")
    prepare.add_argument("--sources", default="data/sources.json")
    prepare.add_argument("--output", default="data/windows.jsonl")
    prepare.add_argument("--boards-dir", default="data/boards")
    prepare.add_argument("--window-seconds", type=int, default=EPISODE_SECONDS)
    prepare.add_argument("--stride-seconds", type=int, default=30)
    prepare.add_argument("--minimum-seconds", type=int, default=30)
    prepare.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    if args.command == "fixtures":
        create_fixtures()
    else:
        if not 0 < args.minimum_seconds <= args.window_seconds or min(args.stride_seconds, args.jobs) <= 0:
            parser.error("Use positive sizes, a minimum at most as long as a window and at least one worker.")
        prepare_windows(
            project_path(args.sources), project_path(args.output), project_path(args.boards_dir),
            args.window_seconds, args.stride_seconds, args.minimum_seconds, args.jobs,
        )


if __name__ == "__main__":
    main()
