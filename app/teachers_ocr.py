"""Сопоставление ФИО из сканов расписания с ведомостями."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

FILE_DIR = {
    "исип": "ИСиП",
    "оибас": "ОИБАС",
    "пд_": "ПД",
    "пд-": "ПД",
    "псо": "ПСО",
    "пса": "ПСА",
    "сессии_пс": "ПСА",
    "рупо": "РУПО",
    "тэсис": "ТЭСИС",
    "эбпк": "ЭБПК",
}

STOP = {
    "основы",
    "работы",
    "модулю",
    "практика",
    "производственная",
    "обеспечение",
    "деятельности",
    "профессиональной",
    "выполнение",
    "одной",
    "нескольким",
    "профессиям",
    "рабочих",
    "должностям",
    "служащих",
}


def dir_code_from_filename(fname: str) -> str | None:
    f = fname.lower()
    for k, v in FILE_DIR.items():
        if k in f:
            return v
    return None


def dir_code_from_statement(direction: str) -> str:
    d = direction
    if "09.02.07" in d or d.startswith("ИСиП"):
        return "ИСиП"
    if "10.02.05" in d or d.startswith("ОИБАС"):
        return "ОИБАС"
    if "20.02.01" in d or d.startswith("ЭБПК"):
        return "ЭБПК"
    if "09.02.12" in d or "ТЭСИС" in d or "ТЕХНИЧЕСКАЯ ЭКСПЛУАТАЦИЯ" in d.upper():
        return "ТЭСИС"
    if "40.02.02" in d or d.startswith("ПД"):
        return "ПД"
    if "социальн" in d.lower() or d.startswith("ПСО"):
        return "ПСО"
    if "судебн" in d.lower() or d.startswith("ПСА"):
        return "ПСА"
    if d.startswith("РУПО") or "рупо" in d.lower():
        return "РУПО"
    return d[:8]


def is_name(t: str) -> bool:
    t = t.strip()
    low = t.lower()
    if low in {"экзаменатора и", "ассистента", "ф.и.о.", "спортзал", "директор", "доцент"}:
        return False
    if re.match(r"^[А-ЯЁ][а-яё]{3,}(?:\s+[A-ZА-ЯЁ3ЗН][.\s]*[A-ZА-ЯЁ3ЗАаНн]\.?)?$", t):
        return True
    return False


def norm_name(t: str) -> str:
    t = " ".join(t.strip().split())
    repl = {
        "3.А": "З.А",
        "3.3": "З.З",
        "H.A": "Н.А",
        "A.A": "А.А",
        "A.А": "А.А",
        "YA.": "Я.А.",
        "3.Т": "З.Т",
        "A.Х": "А.Х",
    }
    for a, b in repl.items():
        t = t.replace(a, b)
    return t


def subject_words(text: str) -> set[str]:
    words = re.findall(r"[а-яё]{5,}", (text or "").lower().replace("ё", "е"))
    return {w for w in words if w not in STOP}


def load_windows(ocr_json: Path) -> list[dict]:
    ocr = json.loads(ocr_json.read_text())
    windows = []
    for fname, items in ocr.items():
        direction = dir_code_from_filename(fname)
        rows = defaultdict(list)
        for it in items:
            rows[round(it["yc"] / 0.014)].append(it)
        keys = sorted(rows, reverse=True)
        byk = {k: sorted(rows[k], key=lambda z: z["x"]) for k in keys}
        current_course = ""
        for i, k in enumerate(keys):
            rs = byk[k]
            line = " ".join(z["t"] for z in rs)
            mcourse = re.search(r"(\d)\s*курс", line, re.I)
            if mcourse:
                current_course = mcourse.group(1)
            # window of nearby rows
            near = []
            for j in range(max(0, i - 2), min(len(keys), i + 3)):
                near.extend(byk[keys[j]])
            groups = [
                z["t"]
                for z in rs
                if 0.27 <= z["x"] <= 0.40 and re.fullmatch(r"\d+[A-Za-zА-Яа-я_]*", z["t"])
            ]
            days = [int(z["t"]) for z in near if 0.35 <= z["x"] <= 0.50 and re.fullmatch(r"\d{1,2}", z["t"])]
            months = []
            for z in near:
                tl = z["t"].lower()
                if "декабр" in tl:
                    months.append(12)
                if "январ" in tl:
                    months.append(1)
            times = []
            for z in near:
                m = re.search(r"(\d{1,2})[:.](\d{2})", z["t"])
                if m and 0.42 <= z["x"] <= 0.55:
                    times.append(f"{int(m.group(1)):02d}:{m.group(2)}")
            names = [norm_name(z["t"]) for z in near if z["x"] >= 0.60 and is_name(z["t"])]
            left = " ".join(z["t"] for z in near if z["x"] < 0.32)
            if not groups and not days:
                continue
            windows.append(
                {
                    "direction": direction,
                    "course": current_course,
                    "groups": list(dict.fromkeys(groups)),
                    "days": list(dict.fromkeys(days)),
                    "months": list(dict.fromkeys(months)),
                    "times": list(dict.fromkeys(times)),
                    "names": list(dict.fromkeys(names)),
                    "subject": left,
                    "page": fname,
                }
            )
    return windows


def best_teacher(stmt, windows: list[dict]) -> str:
    dk = dir_code_from_statement(stmt.direction)
    day = stmt.exam_date.day
    mon = stmt.exam_date.month
    g = str(stmt.group_name)
    g0 = g.split("_")[0]
    time = (stmt.exam_time or "")[:5]
    sw = subject_words(stmt.subject)
    best = (0, [])
    for w in windows:
        if w["direction"] != dk:
            continue
        score = 0
        ocr_w = subject_words(w["subject"])
        overlap = len(sw & ocr_w)
        pref = 0
        for a in sw:
            if any(a[:5] in b or b[:5] in a for b in ocr_w):
                pref += 1
        subj_hit = max(overlap, pref)
        day_hit = day in w["days"]
        time_hit = bool(time and time in w["times"])
        month_ok = (not w["months"]) or (mon in w["months"])
        if not month_ok:
            continue
        group_hit = g in w["groups"] or g0 in w["groups"]
        if not day_hit and not (time_hit and subj_hit):
            continue
        if subj_hit == 0 and not group_hit:
            continue
        if day_hit:
            score += 5
        if time_hit:
            score += 3
        if w["months"] and mon in w["months"]:
            score += 2
        if g in w["groups"] or g0 in w["groups"]:
            score += 4
        if w["course"] and str(stmt.course) == w["course"]:
            score += 1
        score += 3 * subj_hit
        if not w["names"]:
            continue
        if score > best[0]:
            best = (score, w["names"])
    if best[0] < 8:
        return ""
    # keep 1-2 people
    names = [n for n in best[1] if len(n) > 3][:2]
    return ", ".join(names)
