"""Módulos 4 y 6 - Identificación del infractor y registro forense.

Por cada hallazgo se crea un expediente con:
  * 3 fotogramas (antes / durante / después) con la moto resaltada
  * versión con rostros difuminados para informes
  * recorte de la moto (para placa / descripción)
  * clip de video de ~4 s
  * huella SHA-256 de cada archivo (integridad de la evidencia)
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import cv2
import numpy as np

from . import config

COLOR_NAMES = [  # (nombre, H mín, H máx) en escala OpenCV 0..180
    ("rojo", 0, 8), ("naranja", 8, 20), ("amarillo", 20, 33), ("verde", 33, 85),
    ("celeste", 85, 100), ("azul", 100, 130), ("morado", 130, 155), ("rosado", 155, 170), ("rojo", 170, 181),
]


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def color_name(crop: np.ndarray) -> str:
    if crop.size == 0:
        return "indeterminado"
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(int)
    s, v = hsv[:, 1], hsv[:, 2]
    if np.median(v) < 55:
        return "negro"
    colored = hsv[(s > 70) & (v > 60)]
    if len(colored) < 0.15 * len(hsv):
        return "blanco" if np.median(v) > 170 else "gris"
    h = np.median(colored[:, 0])
    for name, a, b in COLOR_NAMES:
        if a <= h < b:
            return name
    return "indeterminado"


def read_frame(cap, f: int):
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, f))
    ok, fr = cap.read()
    return fr if ok else None


def box_at(track: dict, f: int):
    i = min(range(len(track["frames"])), key=lambda k: abs(track["frames"][k] - f))
    return track["boxes"][i]


def annotate(fr, box, label, color=(40, 40, 230)):
    out = fr.copy()
    x1, y1, x2, y2 = map(int, box)
    cv2.rectangle(out, (x1, y1), (x2, y2), color, 3)
    (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
    cv2.rectangle(out, (x1, max(0, y1 - th - 10)), (x1 + tw + 8, y1), color, -1)
    cv2.putText(out, label, (x1 + 4, y1 - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
    return out


def blur_faces(fr, persons):
    """Difumina la parte superior (cabeza) de cada persona detectada."""
    out = fr.copy()
    for x1, y1, x2, y2, *_ in persons:
        x1, y1, x2, y2 = map(int, (x1, y1, x2, y2))
        hh = max(4, int((y2 - y1) * 0.28))
        roi = out[max(0, y1):y1 + hh, max(0, x1):x2]
        if roi.size:
            k = max(7, (min(roi.shape[:2]) // 2) * 2 + 1)
            out[max(0, y1):y1 + hh, max(0, x1):x2] = cv2.GaussianBlur(roi, (k, k), 0)
    return out


def describe_local(crop_moto: np.ndarray, crop_rider: np.ndarray | None, occupants: int) -> str:
    moto = color_name(crop_moto[int(crop_moto.shape[0] * 0.4):]) if crop_moto.size else "indeterminado"
    parts = [f"Motocicleta de color predominante {moto}"]
    if crop_rider is not None and crop_rider.size:
        h = crop_rider.shape[0]
        parts.append(f"conductor con prenda superior {color_name(crop_rider[int(h * 0.25):int(h * 0.6)])}")
    if occupants:
        parts.append(f"{occupants} ocupante(s)")
    return ", ".join(parts) + "."


def build(case_id: int, video_id: str, track: dict, finding: dict, persons_by_frame, fps: float,
          occupants: int = 0) -> tuple[dict, dict, dict]:
    folder = config.EVIDENCE / f"caso_{case_id:05d}"
    folder.mkdir(parents=True, exist_ok=True)
    src = config.VIDEOS_WEB / f"{video_id}.mp4"
    cap = cv2.VideoCapture(str(src))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    f0 = finding["frame"]
    label = f"#{track['id']} {finding['rule_name']}"
    files = {}
    crop_moto = crop_rider = None
    for name, df in (("antes", -int(fps)), ("durante", 0), ("despues", int(fps))):
        f = min(max(0, f0 + df), n - 1)
        fr = read_frame(cap, f)
        if fr is None:
            continue
        box = box_at(track, f)
        p = folder / f"{name}.jpg"
        cv2.imwrite(str(p), annotate(fr, box, label), [cv2.IMWRITE_JPEG_QUALITY, 90])
        files[name] = p
        near = min(persons_by_frame, key=lambda k: abs(k - f)) if persons_by_frame else None
        pb = folder / f"{name}_anonimo.jpg"
        cv2.imwrite(str(pb), annotate(blur_faces(fr, persons_by_frame.get(near, [])), box, label))
        files[f"{name}_anonimo"] = pb
        if name == "durante":
            x1, y1, x2, y2 = map(int, box)
            h = y2 - y1
            H, W = fr.shape[:2]
            crop_moto = fr[max(0, y1):y2, max(0, x1):x2]
            crop_full = fr[max(0, y1 - int(1.1 * h)):y2, max(0, x1 - h // 4):min(W, x2 + h // 4)]
            crop_rider = fr[max(0, y1 - int(1.0 * h)):y1 + h // 3, max(0, x1):x2]
            pc = folder / "recorte.jpg"
            if crop_full.size:
                big = cv2.resize(crop_full, None, fx=max(1, 300 / max(1, crop_full.shape[0])),
                                 fy=max(1, 300 / max(1, crop_full.shape[0])), interpolation=cv2.INTER_CUBIC)
                cv2.imwrite(str(pc), big)
                files["recorte"] = pc
    cap.release()
    clip = folder / "clip.mp4"
    t0 = max(0.0, f0 / fps - 2.0)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t0:.2f}", "-i", str(src), "-t", "4",
                    "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(clip)], check=False)
    if clip.exists():
        files["clip"] = clip
    rel = {k: str(v.relative_to(config.DATA)).replace("\\", "/") for k, v in files.items()}
    hashes = {k: sha256(v) for k, v in files.items()}
    desc = describe_local(crop_moto if crop_moto is not None else np.zeros((0, 0, 3), np.uint8),
                          crop_rider, occupants)
    return rel, hashes, {"description": desc, "crop": files.get("recorte")}
