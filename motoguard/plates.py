"""Lectura de placas: OCR en varios fotogramas + votación por carácter.

Usa EasyOCR (preentrenado) sobre la mitad inferior de la moto en los
fotogramas donde la moto se ve más grande. Valida con el formato boliviano
(3-4 dígitos + 3 letras) y corrige confusiones típicas según la posición.
"""
from __future__ import annotations

import re
from collections import Counter

import cv2

_reader = None
PLATE_RE = re.compile(r"^\d{3,4}[A-Z]{3}$")
TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "B": "8", "G": "6", "T": "7"}
TO_ALPHA = {v: k for k, v in {"O": "0", "I": "1", "Z": "2", "S": "5", "B": "8", "G": "6", "T": "7"}.items()}


def reader():
    global _reader
    if _reader is None:
        import easyocr
        _reader = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _reader


def normalize(txt: str) -> str | None:
    s = re.sub(r"[^A-Z0-9]", "", txt.upper())
    for nd in (4, 3):
        if len(s) != nd + 3:
            continue
        fixed = "".join(TO_DIGIT.get(c, c) for c in s[:nd]) + "".join(TO_ALPHA.get(c, c) for c in s[nd:])
        if PLATE_RE.match(fixed):
            return fixed
    return None


def read_plate(video_path: str, track: dict, max_frames: int = 4) -> tuple[str | None, float]:
    try:
        r = reader()
    except Exception:
        return None, 0.0
    order = sorted(range(len(track["boxes"])),
                   key=lambda i: -(track["boxes"][i][2] - track["boxes"][i][0]) * (track["boxes"][i][3] - track["boxes"][i][1]))
    cap = cv2.VideoCapture(video_path)
    reads = []
    for i in order[:max_frames]:
        cap.set(cv2.CAP_PROP_POS_FRAMES, track["frames"][i])
        ok, fr = cap.read()
        if not ok:
            continue
        x1, y1, x2, y2 = map(int, track["boxes"][i])
        crop = fr[y1 + (y2 - y1) // 3:y2, max(0, x1):x2]
        if crop.size == 0 or crop.shape[0] < 12:
            continue
        crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        for _, txt, conf in r.readtext(crop, allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):
            p = normalize(txt)
            if p:
                reads.append((p, conf))
    cap.release()
    if not reads:
        return None, 0.0
    # votación carácter por carácter entre lecturas de igual longitud
    L = Counter(len(p) for p, _ in reads).most_common(1)[0][0]
    same = [(p, c) for p, c in reads if len(p) == L]
    plate = "".join(Counter(p[k] for p, _ in same).most_common(1)[0][0] for k in range(L))
    return plate, round(sum(c for _, c in same) / len(same), 2)
