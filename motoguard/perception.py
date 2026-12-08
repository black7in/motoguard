"""Módulo 1 - Percepción: detección (YOLO11) + seguimiento (ByteTrack).

Procesa el video una sola vez y guarda todas las detecciones con su
identificador de seguimiento en data/tracks/<video_id>.json. El resto del
sistema (escena, reglas, evidencias) trabaja sobre ese archivo, por eso se
puede re-analizar con reglas nuevas sin volver a ejecutar la red neuronal.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import cv2

from . import config


def transcode_for_web(src: Path, video_id: str) -> Path:
    """Convierte el video a H.264 para que el navegador lo reproduzca."""
    out = config.VIDEOS_WEB / f"{video_id}.mp4"
    if not out.exists():
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-an", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
             "-vf", "scale='min(1280,iw)':-2", "-movflags", "+faststart", str(out)],
            check=True,
        )
    return out


def run(src: Path, video_id: str, weights: str = config.DETECTOR_WEIGHTS,
        img_size: int = config.IMG_SIZE, target_fps: int = config.TARGET_FPS,
        progress=print) -> Path:
    from ultralytics import YOLO

    web = transcode_for_web(src, video_id)
    cap = cv2.VideoCapture(str(web))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    step = max(1, round(fps / target_fps))

    model = YOLO(str(config.MODELS / weights) if (config.MODELS / weights).exists() else weights)
    classes = list(config.COCO.keys())

    dets: list[list] = []
    t0 = time.time()
    idx = 0
    thumb_saved = False
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if idx % step == 0:
            if not thumb_saved:
                cv2.imwrite(str(config.TRACKS / f"{video_id}.jpg"), frame)
                thumb_saved = True
            res = model.track(frame, persist=True, tracker="bytetrack.yaml", classes=classes,
                              conf=0.2, iou=0.5, imgsz=img_size, verbose=False)[0]
            b = res.boxes
            if b is not None and len(b):
                ids = b.id.int().tolist() if b.id is not None else [-1] * len(b)
                for tid, c, cf, xy in zip(ids, b.cls.int().tolist(), b.conf.tolist(), b.xyxy.tolist()):
                    dets.append([idx, tid, c, round(cf, 3), *[round(v, 1) for v in xy]])
            done = idx / max(1, n_frames)
            if (idx // step) % 30 == 0:
                el = time.time() - t0
                progress(f"  percepción {done:5.1%}  ({el:.0f}s)")
        idx += 1
    cap.release()

    out = config.TRACKS / f"{video_id}.json"
    out.write_text(json.dumps({
        "video_id": video_id, "source": src.name, "fps": fps, "frames": idx, "step": step,
        "width": w, "height": h, "weights": weights, "classes": config.COCO,
        "fields": ["frame", "track_id", "cls", "conf", "x1", "y1", "x2", "y2"],
        "dets": dets,
    }))
    progress(f"  percepción lista: {len(dets)} detecciones en {time.time() - t0:.0f}s")
    return out


def load(video_id: str) -> dict:
    return json.loads((config.TRACKS / f"{video_id}.json").read_text())
