"""Módulo 2 - Modelo de la escena.

Combina dos fuentes:
  * Lo que el operador confirma/dibuja (config/scenes/<video_id>.json):
    líneas de detención, pasos peatonales, aceras, semáforo y movimientos
    prohibidos. Todas las coordenadas están normalizadas (0..1).
  * Lo que el sistema APRENDE de las trayectorias observadas: los movimientos
    habituales de la intersección (entrada -> salida) y el campo de flujo
    (sentido de circulación por zona), usado para detectar contramano.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

import cv2
import numpy as np

from . import config
from .geometry import border_side, unit

DEFAULT_SCENE = {
    "intersection_id": None,
    "light": {"mode": "none", "roi": None,
              "schedule": {"green": 20, "yellow": 3, "red": 20, "offset": 0}},
    "stop_lines": [],
    "crosswalks": [],
    "sidewalks": [],
    "prohibited_movements": [],
    "uturn_prohibited": True,
}

SIDE_NAMES = {"N": "norte", "S": "sur", "E": "este", "O": "oeste"}


def scene_path(video_id: str):
    return config.SCENES / f"{video_id}.json"


def load_scene(video_id: str) -> dict:
    p = scene_path(video_id)
    s = json.loads(json.dumps(DEFAULT_SCENE))
    if p.exists():
        s.update(json.loads(p.read_text(encoding="utf-8")))
    return s


def save_scene(video_id: str, scene: dict) -> None:
    scene_path(video_id).write_text(json.dumps(scene, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- semáforo
def _classify_light(crop: np.ndarray) -> str:
    if crop.size == 0:
        return "unknown"
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    lit = (v > 150) & (s > 90)
    red = lit & ((h < 10) | (h > 160))
    yellow = lit & (h >= 12) & (h <= 35)
    green = lit & (h >= 40) & (h <= 95)
    counts = {"red": int(red.sum()), "yellow": int(yellow.sum()), "green": int(green.sum())}
    best = max(counts, key=counts.get)
    return best if counts[best] >= max(4, 0.01 * crop.shape[0] * crop.shape[1]) else "unknown"


def light_states(video_id: str, scene: dict, tr: dict) -> dict[int, str]:
    """Estado del semáforo en cada fotograma analizado."""
    light = scene.get("light") or {}
    mode = light.get("mode", "none")
    fps, step, n = tr["fps"], tr["step"], tr["frames"]
    frames = range(0, n, step)
    if mode == "schedule":
        sc = light["schedule"]
        cycle = sc["green"] + sc["yellow"] + sc["red"]
        out = {}
        for f in frames:
            t = (f / fps + sc.get("offset", 0)) % cycle
            out[f] = "green" if t < sc["green"] else "yellow" if t < sc["green"] + sc["yellow"] else "red"
        return out
    if mode == "roi" and light.get("roi"):
        key = "_".join(f"{v:.4f}" for v in light["roi"])
        cache = config.TRACKS / f"{video_id}.light.json"
        if cache.exists():
            c = json.loads(cache.read_text())
            if c.get("key") == key:
                return {int(k): v for k, v in c["states"].items()}
        x1, y1, x2, y2 = light["roi"]
        W, H = tr["width"], tr["height"]
        cap = cv2.VideoCapture(str(config.VIDEOS_WEB / f"{video_id}.mp4"))
        raw, idx = {}, 0
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            if idx % step == 0:
                raw[idx] = _classify_light(fr[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)])
            idx += 1
        cap.release()
        # suavizado temporal: moda en una ventana de ~1 s
        keys = sorted(raw)
        win = max(1, int(fps / step))
        out = {}
        for i, f in enumerate(keys):
            vals = [raw[k] for k in keys[max(0, i - win):i + win + 1] if raw[k] != "unknown"]
            out[f] = Counter(vals).most_common(1)[0][0] if vals else "unknown"
        cache.write_text(json.dumps({"key": key, "states": out}))
        return out
    return {f: "unknown" for f in frames}


# ------------------------------------------------- aprendizaje de la escena
def movement_of(points: list[tuple[float, float]]) -> tuple[str | None, str | None]:
    if len(points) < 2:
        return None, None
    return border_side(*points[0]), border_side(*points[-1])


def learn(tracks: dict, grid=(16, 9)) -> dict:
    """Aprende movimientos habituales y el campo de flujo a partir de
    las trayectorias de todos los vehículos."""
    gx, gy = grid
    acc = defaultdict(lambda: [0.0, 0.0, 0])
    movements = Counter()
    for t in tracks.values():
        if t["cls"] not in config.VEHICLES or len(t["pts"]) < 6:
            continue
        pts = t["pts"]
        a, b = movement_of(pts)
        if a and b:
            movements[f"{a}→{b}"] += 1
        for (x0, y0), (x1, y1) in zip(pts[:-3], pts[3:]):
            u = unit(x1 - x0, y1 - y0)
            if u == (0.0, 0.0) or abs(x1 - x0) + abs(y1 - y0) < 0.004:
                continue
            c = (min(gx - 1, int(x0 * gx)), min(gy - 1, int(y0 * gy)))
            acc[c][0] += u[0]
            acc[c][1] += u[1]
            acc[c][2] += 1
    flow = {}
    for (cx, cy), (sx, sy, n) in acc.items():
        if n >= 6:
            mx, my = sx / n, sy / n
            consistency = (mx * mx + my * my) ** 0.5
            if consistency >= 0.6:
                flow[f"{cx},{cy}"] = [*unit(mx, my), n, round(consistency, 2)]
    return {"grid": list(grid), "flow": flow,
            "movements": [{"movement": m, "count": c,
                           "label": f"de {SIDE_NAMES[m[0]]} a {SIDE_NAMES[m[-1]]}"}
                          for m, c in movements.most_common()]}
