"""Módulos 3 y 5 - Eventos de trayectoria, motor de reglas y mala conducción.

1. Reconstruye las trayectorias a partir de las detecciones guardadas.
2. Extrae EVENTOS para cada motocicleta (cruce de línea, permanencia en
   zonas, movimiento entrada->salida, contramano, ocupantes, zigzag, PET...).
3. Aplica las reglas de config/rules.yaml sobre esos eventos.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np
import yaml

from . import config, scene as scene_mod
from .geometry import dot, point_in_poly, segments_intersect, unit

SPEED_STOP = 0.35  # "alturas de moto" por segundo por debajo de lo cual se considera detenida


# ------------------------------------------------------------- trayectorias
def build_tracks(tr: dict) -> dict:
    W, H, fps = tr["width"], tr["height"], tr["fps"]
    raw = defaultdict(list)
    persons_by_frame = defaultdict(list)
    for f, tid, c, cf, x1, y1, x2, y2 in tr["dets"]:
        cls = config.COCO.get(c, str(c))
        if cls == "person":
            persons_by_frame[f].append((x1, y1, x2, y2, tid))
        if tid < 0 or cls == "traffic light":
            continue
        raw[tid].append((f, cls, cf, (x1, y1, x2, y2)))
    tracks = {}
    for tid, items in raw.items():
        if len(items) < 5:
            continue
        cls = Counter(i[1] for i in items).most_common(1)[0][0]
        frames = [i[0] for i in items]
        boxes = [i[3] for i in items]
        gx = np.array([(b[0] + b[2]) / 2 / W for b in boxes])
        gy = np.array([b[3] / H for b in boxes])   # punto de apoyo en el suelo
        k = min(5, len(gx))
        if k >= 3:
            ker = np.ones(k) / k
            gx = np.convolve(np.pad(gx, (k // 2, k - 1 - k // 2), mode="edge"), ker, "valid")
            gy = np.convolve(np.pad(gy, (k // 2, k - 1 - k // 2), mode="edge"), ker, "valid")
        hgt = float(np.median([b[3] - b[1] for b in boxes])) / H
        tracks[tid] = {
            "id": tid, "cls": cls, "frames": frames, "boxes": boxes,
            "conf": float(np.mean([i[2] for i in items])),
            "pts": list(zip(gx.tolist(), gy.tolist())), "h": max(hgt, 1e-3),
        }
    return tracks, persons_by_frame


def speeds(t: dict, fps: float) -> list[float]:
    """Velocidad en alturas-de-vehículo por segundo (independiente del zoom)."""
    pts, fr = t["pts"], t["frames"]
    out = [0.0]
    for i in range(1, len(pts)):
        j = max(0, i - 3)
        dt = (fr[i] - fr[j]) / fps
        d = math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1])
        out.append(d / t["h"] / dt if dt > 0 else 0.0)
    return out


# ----------------------------------------------------------------- eventos
def count_occupants(t: dict, persons_by_frame) -> tuple[int, float]:
    counts = []
    for f, (x1, y1, x2, y2) in zip(t["frames"], t["boxes"]):
        w, h = x2 - x1, y2 - y1
        n = 0
        for px1, py1, px2, py2, _ in persons_by_frame.get(f, []):
            cx = (px1 + px2) / 2
            pw, ph = px2 - px1, py2 - py1
            # la persona debe estar "montada": centro dentro de la moto, pies sobre el asiento
            ix = max(0, min(x2, px2) - max(x1, px1)) * max(0, min(y2, py2) - max(y1, py1))
            if x1 + 0.1 * w <= cx <= x2 - 0.1 * w and y1 <= py2 <= y2 and py1 < y1 \
                    and pw < 0.9 * w and ix / max(1, pw * ph) > 0.25:
                n += 1
        counts.append(n)
    riding = [c for c in counts if c > 0]
    if len(riding) < 5:
        return (max(counts) if counts else 0), 0.0
    c = Counter(riding)
    # número de ocupantes = el máximo que se observa de forma consistente
    for k in sorted(c, reverse=True):
        support = sum(v for kk, v in c.items() if kk >= k) / len(riding)
        if support >= 0.5 and sum(v for kk, v in c.items() if kk >= k) >= 5:
            return k, round(support, 2)
    return Counter(riding).most_common(1)[0][0], 1.0


def red_elapsed(lights: dict, f: int, fps: float) -> float:
    """Segundos que lleva el semáforo en rojo en el fotograma f."""
    if lights.get(f) != "red":
        return 0.0
    keys = sorted(k for k in lights if k <= f)
    start = f
    for k in reversed(keys):
        if lights[k] == "red":
            start = k
        else:
            break
    return (f - start) / fps


def track_events(t, ctx) -> list[dict]:
    fps, scene, lights = ctx["fps"], ctx["scene"], ctx["lights"]
    pts, fr = t["pts"], t["frames"]
    sp = speeds(t, fps)
    ev = []

    # Cruce de línea de detención
    for line in scene.get("stop_lines", []):
        p1, p2 = line["p1"], line["p2"]
        d = line.get("dir")
        for i in range(1, len(pts)):
            if segments_intersect(pts[i - 1], pts[i], p1, p2):
                mv = unit(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
                if d and dot(mv, unit(*d)) <= 0:
                    continue
                f = fr[i]
                ev.append({"type": "cross_stop_line", "frame": f, "line": line.get("name", "línea"),
                           "light": lights.get(f, "unknown"),
                           "red_elapsed": round(red_elapsed(lights, f, fps), 2)})
                break

    # Permanencia en zonas (paso peatonal / acera)
    for ztype, key in (("crosswalk", "crosswalks"), ("sidewalk", "sidewalks")):
        for zi, zone in enumerate(scene.get(key, [])):
            poly = zone["poly"] if isinstance(zone, dict) else zone
            name = zone.get("name") if isinstance(zone, dict) else f"{ztype} {zi + 1}"
            inside = [point_in_poly(x, y, poly) for x, y in pts]
            if not any(inside):
                continue
            idx = [i for i, v in enumerate(inside) if v]
            dur = (fr[idx[-1]] - fr[idx[0]]) / fps
            stopped = sum(1 for i in idx if sp[i] < SPEED_STOP) * ctx["step"] / fps
            mid = idx[len(idx) // 2]
            ev.append({"type": "zone_dwell", "frame": fr[mid], "zone_type": ztype, "zone": name,
                       "duration": round(dur, 2), "stopped": round(stopped, 2),
                       "light": lights.get(fr[mid], "unknown")})

    # Movimiento entrada -> salida (aprendido) y vuelta en U
    a, b = scene_mod.movement_of(pts)
    if a and b:
        mv = f"{a}→{b}"
        freq = ctx["movement_counts"].get(mv, 0)
        total = ctx["movement_total"]
        # vuelta en U real: entra y sale por el mismo lado tras adentrarse en la intersección
        depth = {"N": lambda p: p[1], "S": lambda p: 1 - p[1], "O": lambda p: p[0], "E": lambda p: 1 - p[0]}[a]
        dur = (fr[-1] - fr[0]) / fps
        uturn = a == b and max(depth(p) for p in pts) > 0.35 and dur > 1.5
        ev.append({"type": "movement", "frame": fr[-1], "movement": mv,
                   "label": f"de {scene_mod.SIDE_NAMES[a]} a {scene_mod.SIDE_NAMES[b]}",
                   "prohibited": mv in scene.get("prohibited_movements", []),
                   "uturn": uturn and scene.get("uturn_prohibited", True),
                   "rare": total >= 12 and freq <= max(1, 0.04 * total) and a != b and dur > 1.0,
                   "frequency": freq})

    # Contramano frente al campo de flujo aprendido
    flow, (gx, gy) = ctx["flow"], ctx["grid"]
    run, best, best_f = 0, 0, None
    for i in range(3, len(pts)):
        mv = (pts[i][0] - pts[i - 3][0], pts[i][1] - pts[i - 3][1])
        if abs(mv[0]) + abs(mv[1]) < 0.004:
            run = 0
            continue
        c = flow.get(f"{min(gx - 1, int(pts[i][0] * gx))},{min(gy - 1, int(pts[i][1] * gy))}")
        if c and c[2] >= 8 and dot(unit(*mv), (c[0], c[1])) < -0.5:
            run += 1
            if run > best:
                best, best_f = run, fr[i]
        else:
            run = 0
    if best:
        ev.append({"type": "wrong_way", "frame": best_f, "duration": round(best * ctx["step"] / fps, 2)})

    # Ocupantes
    n, sup = count_occupants(t, ctx["persons_by_frame"])
    if n:
        ev.append({"type": "occupants", "frame": fr[len(fr) // 2], "count": n, "support": sup})

    # Casco (si el módulo de casco está disponible)
    if t.get("helmet"):
        ev.append({"type": "helmet", "frame": t["helmet"]["frame"], **t["helmet"]})

    # Zigzag: cambios bruscos y alternados de rumbo
    heads = []
    for i in range(4, len(pts), 2):
        dx, dy = pts[i][0] - pts[i - 4][0], pts[i][1] - pts[i - 4][1]
        if math.hypot(dx, dy) / t["h"] > 0.25:
            heads.append((fr[i], math.atan2(dy, dx)))
    changes, last_sign, zf = 0, 0, None
    for (f0, h0), (f1, h1) in zip(heads, heads[1:]):
        d = (h1 - h0 + math.pi) % (2 * math.pi) - math.pi
        if abs(d) > math.radians(14):
            s = 1 if d > 0 else -1
            if last_sign and s != last_sign:
                changes += 1
                zf = f1
            last_sign = s
    if changes:
        ev.append({"type": "zigzag", "frame": zf, "changes": changes})

    for e in ev:
        e["t"] = round(e["frame"] / fps, 2)
    return ev


def rider_ids(tracks: dict) -> set[int]:
    """Personas que van montadas en una moto o bicicleta (no son peatones)."""
    by_frame = defaultdict(list)
    for t in tracks.values():
        if t["cls"] in ("motorcycle", "bicycle"):
            for f, b in zip(t["frames"], t["boxes"]):
                by_frame[f].append(b)
    out = set()
    for t in tracks.values():
        if t["cls"] != "person":
            continue
        hits = 0
        for f, (x1, y1, x2, y2) in zip(t["frames"], t["boxes"]):
            cx = (x1 + x2) / 2
            if any(b[0] <= cx <= b[2] and b[1] - (b[3] - b[1]) <= y2 <= b[3] for b in by_frame.get(f, [])):
                hits += 1
        if hits >= 0.4 * len(t["frames"]):
            out.add(t["id"])
    return out


def conflicts(tracks: dict, fps: float, grid=(32, 18)) -> dict[int, list[dict]]:
    """PET: tiempo entre que un usuario deja una celda y otro la ocupa,
    para trayectorias que se cruzan (ángulo > 45°)."""
    gx, gy = grid
    riders = rider_ids(tracks)
    occ = defaultdict(list)  # celda -> [(tid, t_in, t_out, heading)]
    for t in tracks.values():
        if t["cls"] not in config.VEHICLES | {"person"} or len(t["pts"]) < 10 or t["id"] in riders:
            continue
        sp = speeds(t, fps)
        min_sp = 0.4 if t["cls"] == "person" else 1.0
        cells = {}
        for i, (x, y) in enumerate(t["pts"]):
            if sp[i] < min_sp:        # solo usuarios en movimiento generan conflictos
                continue
            c = (int(x * gx), int(y * gy))
            tt = t["frames"][i] / fps
            j = max(0, i - 3)
            hd = unit(x - t["pts"][j][0], y - t["pts"][j][1])
            if c not in cells:
                cells[c] = [tt, tt, hd]
            else:
                cells[c][1] = tt
                if hd != (0.0, 0.0):
                    cells[c][2] = hd
        for c, (a, b, hd) in cells.items():
            occ[c].append((t["id"], a, b, hd))
    out = defaultdict(list)
    for c, lst in occ.items():
        lst.sort(key=lambda r: r[1])
        for i, (ta, a_in, a_out, ha) in enumerate(lst):
            for tb, b_in, b_out, hb in lst[i + 1:]:
                if tb == ta:
                    continue
                pet = b_in - a_out
                if pet < 0 or pet > 1.5:
                    continue
                if ha == (0.0, 0.0) or hb == (0.0, 0.0) or abs(dot(ha, hb)) > 0.5:
                    continue
                A, B = tracks[ta], tracks[tb]
                for me, other, when in ((A, B, a_out), (B, A, b_in)):
                    if me["cls"] == "motorcycle":
                        out[me["id"]].append({"type": "conflict", "frame": int(round(when * fps)),
                                              "t": round(when, 2), "pet": round(pet, 2),
                                              "other_cls": other["cls"], "other_id": other["id"]})
    # quedarse con el conflicto más grave por pareja
    for tid in out:
        best = {}
        for e in out[tid]:
            k = e["other_id"]
            if k not in best or e["pet"] < best[k]["pet"]:
                best[k] = e
        out[tid] = list(best.values())
    return out


# ----------------------------------------------------------- motor reglas
def load_rules() -> list[dict]:
    return yaml.safe_load(config.RULES_FILE.read_text(encoding="utf-8"))["rules"]


def save_rules(rules: list[dict]) -> None:
    head = config.RULES_FILE.read_text(encoding="utf-8").split("rules:")[0]
    config.RULES_FILE.write_text(head + yaml.safe_dump({"rules": rules}, allow_unicode=True, sort_keys=False),
                                 encoding="utf-8")


def matches(cond: dict, ev: dict) -> bool:
    for k, v in (cond or {}).items():
        if k.startswith("min_"):
            if ev.get(k[4:], -math.inf) < v:
                return False
        elif k.startswith("max_"):
            if ev.get(k[4:], math.inf) > v:
                return False
        elif isinstance(v, list):
            if ev.get(k) not in v:
                return False
        elif ev.get(k) != v:
            return False
    return True


LIGHT_ES = {"red": "rojo", "green": "verde", "yellow": "amarillo", "unknown": "desconocido"}
CLS_ES = {"person": "peatón", "car": "automóvil", "motorcycle": "motocicleta", "bus": "bus",
          "truck": "camión", "bicycle": "bicicleta"}


def explain(rule: dict, e: dict, tid: int) -> str:
    m = f"Motocicleta #{tid}"
    t = e["t"]
    ty = e["type"]
    if ty == "cross_stop_line":
        return f"{m} cruzó la {e['line']} en t={t:.1f}s con el semáforo en {LIGHT_ES[e['light']]} desde hacía {e['red_elapsed']:.1f}s."
    if ty == "zone_dwell":
        z = "el paso peatonal" if e["zone_type"] == "crosswalk" else "la acera"
        return f"{m} permaneció {e['duration']:.1f}s sobre {z} ({e['zone']}), {e['stopped']:.1f}s detenida."
    if ty == "movement":
        extra = " (vuelta en U)" if e["uturn"] else ""
        return f"{m} realizó el movimiento {e['label']}{extra}; observado {e['frequency']} vez/veces en la intersección."
    if ty == "wrong_way":
        return f"{m} circuló {e['duration']:.1f}s en sentido opuesto al flujo aprendido de ese carril."
    if ty == "occupants":
        return f"{m} transporta {e['count']} ocupantes (consistente en el {e['support']:.0%} de los fotogramas)."
    if ty == "helmet":
        return f"{m}: {e['without']} ocupante(s) sin casco (votación en {e.get('votes', 0)} fotogramas)."
    if ty == "conflict":
        return f"{m} pasó por el mismo punto que un {CLS_ES.get(e['other_cls'], e['other_cls'])} con solo {e['pet']:.2f}s de diferencia (PET)."
    if ty == "zigzag":
        return f"{m} cambió de rumbo bruscamente {e['changes']} veces (zigzag)."
    return f"{m}: {rule['name']}"


def analyze(video_id: str, tr: dict, rules: list[dict] | None = None, helmet_fn=None) -> dict:
    rules = rules if rules is not None else load_rules()
    scene = scene_mod.load_scene(video_id)
    tracks, persons_by_frame = build_tracks(tr)
    learned = scene_mod.learn(tracks)
    mcounts = {m["movement"]: m["count"] for m in learned["movements"]}
    lights = scene_mod.light_states(video_id, scene, tr)
    if helmet_fn:
        helmet_fn(tracks)
    ctx = {"fps": tr["fps"], "step": tr["step"], "scene": scene, "lights": lights,
           "persons_by_frame": persons_by_frame, "flow": learned["flow"], "grid": learned["grid"],
           "movement_counts": mcounts, "movement_total": sum(mcounts.values())}
    conf_ev = conflicts(tracks, tr["fps"])
    motos = [t for t in tracks.values() if t["cls"] == "motorcycle" and len(t["pts"]) >= 12]
    findings = []
    for t in motos:
        evs = track_events(t, ctx) + conf_ev.get(t["id"], [])
        t["events"] = evs
        for r in rules:
            if not r.get("enabled", True):
                continue
            hits = [e for e in evs if e["type"] == r["event"] and matches(r.get("conditions"), e)]
            if not hits:
                continue
            e = min(hits, key=lambda x: x.get("pet", 0))  # el más grave
            i = min(range(len(t["frames"])), key=lambda k: abs(t["frames"][k] - e["frame"]))
            findings.append({
                "track_id": t["id"], "rule_id": r["id"], "rule_name": r["name"], "kind": r["kind"],
                "article": r.get("article", ""), "frame": t["frames"][i], "t": e["t"],
                "bbox": [round(v, 1) for v in t["boxes"][i]], "event": e,
                "explanation": explain(r, e, t["id"]), "confidence": round(t["conf"], 2),
            })
    return {"tracks": tracks, "motos": motos, "findings": findings, "learned": learned,
            "lights": lights, "scene": scene}
