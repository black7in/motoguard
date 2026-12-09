"""Detección de casco con un clasificador preentrenado (ONNX) sobre el recorte de cada moto.

Modelo: yomaestro/motorcycle-helmet-classifier (Hugging Face, CC BY 4.0), ConvNeXt-Tiny
entrenado con el conjunto HELMET (Lin et al., 2020, CCTV de Myanmar). Para cada posición
de ocupante (niño delante, conductor, pasajeros 1-3) da: ausente / con casco / sin casco.
Archivo: models/helmet/classifier.onnx (no versionado; ver models/helmet/LEEME.txt).

Para cada moto se evalúan los fotogramas en que se ve más grande y se decide por
votación: un solo fotograma no basta. El caso queda pendiente de validación humana.
"""
from __future__ import annotations

import json
from collections import defaultdict

import cv2
import numpy as np

from . import config

MODEL = config.ROOT / "models" / "helmet" / "classifier.onnx"
P_NO = 0.7           # probabilidad mínima de "sin casco" en una posición
FRAMES_PER_MOTO = 6  # fotogramas evaluados por moto
MIN_VOTES = 3        # fotogramas "sin casco" necesarios...
MIN_SHARE = 0.5      # ...y al menos esta fracción de los evaluados
MIN_BOX_H = 40       # px: motos más pequeñas no se evalúan
MAX_OVERLAP = 0.3    # se descarta el fotograma si otra moto ocupa más de esto del recorte

_sess = None


def available() -> bool:
    if not MODEL.exists():
        return False
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def session():
    global _sess
    if _sess is None:
        import onnxruntime as ort
        _sess = ort.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
    return _sess


def crop_box(b, W, H):
    """Moto + ocupantes (la caja de la moto ampliada hacia arriba) con margen del 15 %."""
    x1, y1, x2, y2 = b
    y1 -= 0.9 * (y2 - y1)
    mw, mh = 0.15 * (x2 - x1), 0.15 * (y2 - y1)
    return (int(max(0, x1 - mw)), int(max(0, y1 - mh)), int(min(W, x2 + mw)), int(min(H, y2 + mh)))


def classify(crop: np.ndarray) -> int:
    """Número de ocupantes sin casco en el recorte (BGR)."""
    img = cv2.resize(crop, (224, 224), interpolation=cv2.INTER_AREA)
    probs = session().run(None, {"image": img[None]})[0][0]   # 5 posiciones x (ausente, casco, sin casco)
    return int(sum(1 for p in probs if p[2] >= P_NO and p[2] > p[1]))


def run(video_id: str, tracks: dict, progress=print) -> dict:
    """Evalúa el casco de cada moto. Devuelve {track_id: resultado} y lo guarda en caché."""
    cache = config.TRACKS / f"{video_id}.helmet.json"
    if cache.exists():
        return {int(k): v for k, v in json.loads(cache.read_text(encoding="utf-8")).items()}
    cap = cv2.VideoCapture(str(config.VIDEOS_WEB / f"{video_id}.mp4"))
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    motos_at = defaultdict(list)  # fotograma -> [(track_id, caja)] de todas las motos
    for t in tracks.values():
        if t["cls"] == "motorcycle":
            for fno, b in zip(t["frames"], t["boxes"]):
                motos_at[fno].append((t["id"], b))

    def crowded(tid, fno, cb):
        area = max(1, (cb[2] - cb[0]) * (cb[3] - cb[1]))
        for oid, o in motos_at[fno]:
            if oid == tid:
                continue
            ix = max(0, min(cb[2], o[2]) - max(cb[0], o[0]))
            iy = max(0, min(cb[3], o[3]) - max(cb[1], o[1]))
            if ix * iy / area > MAX_OVERLAP:
                return True
        return False

    wanted = defaultdict(list)   # fotograma -> [(track_id, caja)]
    for t in tracks.values():
        if t["cls"] != "motorcycle" or len(t["pts"]) < 12:
            continue
        idx = [i for i in range(len(t["boxes"])) if t["boxes"][i][3] - t["boxes"][i][1] >= MIN_BOX_H
               and not crowded(t["id"], t["frames"][i], crop_box(t["boxes"][i], W, H))]
        idx.sort(key=lambda i: -(t["boxes"][i][3] - t["boxes"][i][1]))
        chosen = []   # los más grandes, separados en el tiempo
        for i in idx:
            if all(abs(t["frames"][i] - t["frames"][j]) >= 4 for j in chosen):
                chosen.append(i)
            if len(chosen) == FRAMES_PER_MOTO:
                break
        for i in chosen:
            wanted[t["frames"][i]].append((t["id"], t["boxes"][i]))
    progress(f"[{video_id}] Casco: evaluando {sum(map(len, wanted.values()))} recortes...")
    per = defaultdict(list)      # track_id -> [(fotograma, sin_casco)]
    f, last = 0, max(wanted) if wanted else -1
    while f <= last:
        ok, fr = cap.read()
        if not ok:
            break
        for tid, b in wanted.get(f, []):
            x1, y1, x2, y2 = crop_box(b, W, H)
            if x2 - x1 > 8 and y2 - y1 > 8:
                n = classify(fr[y1:y2, x1:x2])
                if n <= 2:   # 3 o más "sin casco" en un recorte = entraron otras motos; se descarta
                    per[tid].append((f, n))
        f += 1
    cap.release()

    out = {}
    for tid, rows in per.items():
        votes = [r for r in rows if r[1] > 0]
        res = {"evaluated": len(rows), "votes": len(votes), "without": 0}
        if len(votes) >= MIN_VOTES and len(votes) >= MIN_SHARE * len(rows):
            res.update(without=int(np.median([r[1] for r in votes])), frame=votes[len(votes) // 2][0])
        out[tid] = res
    cache.write_text(json.dumps(out), encoding="utf-8")
    n = sum(1 for r in out.values() if r["without"])
    progress(f"[{video_id}] Casco: {len(out)} motos evaluadas, {n} con ocupantes sin casco.")
    return out


def apply(video_id: str, progress=print):
    """Para analysis.analyze(helmet_fn=...): marca t['helmet'] en las motos con ocupantes sin casco."""
    def fn(tracks):
        for tid, r in run(video_id, tracks, progress).items():
            if r.get("without") and tid in tracks:
                tracks[tid]["helmet"] = {k: r[k] for k in ("frame", "without", "votes", "evaluated")}
    return fn
