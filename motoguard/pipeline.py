"""Orquestación: video -> percepción -> análisis -> expedientes."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from . import analysis, config, db, evidence, helmet, perception, plates, vlm


def load_intersections() -> list[dict]:
    p = config.CONFIG / "intersections.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8"))["intersections"] if p.exists() else []


def sync_intersections():
    with db.conn() as c:
        for it in load_intersections():
            c.execute("INSERT OR REPLACE INTO intersections (id,name,lat,lon,description) VALUES (?,?,?,?,?)",
                      (it["id"], it["name"], it["lat"], it["lon"], it.get("description", "")))


def register_video(src: Path, video_id: str, intersection_id: str, name: str, recorded_at: str | None):
    with db.conn() as c:
        c.execute("""INSERT INTO videos (id,intersection_id,name,source,recorded_at) VALUES (?,?,?,?,?)
                     ON CONFLICT(id) DO UPDATE SET intersection_id=excluded.intersection_id,
                     name=excluded.name, recorded_at=COALESCE(excluded.recorded_at, videos.recorded_at)""",
                  (video_id, intersection_id, name, src.name, recorded_at))


def process(src: Path, video_id: str, intersection_id: str, name: str = "",
            recorded_at: str | None = None, force_perception=False, progress=print,
            with_plates=True) -> dict:
    sync_intersections()
    register_video(src, video_id, intersection_id, name or video_id, recorded_at)
    if force_perception or not (config.TRACKS / f"{video_id}.json").exists():
        progress(f"[{video_id}] Percepción (YOLO11 + ByteTrack)...")
        perception.run(src, video_id, progress=progress)
    return reanalyze(video_id, progress=progress, with_plates=with_plates)


def reanalyze(video_id: str, progress=print, with_plates=True) -> dict:
    tr = perception.load(video_id)
    progress(f"[{video_id}] Análisis de escena y reglas...")
    res = analysis.analyze(video_id, tr, helmet_fn=helmet.apply(video_id, progress) if helmet.available() else None)
    fps = tr["fps"]

    with db.conn() as c:
        v = c.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        kept = {(r["track_id"], r["rule_id"]) for r in
                c.execute("SELECT track_id, rule_id FROM cases WHERE video_id=? AND status!='pendiente'", (video_id,))}
        for r in c.execute("SELECT id FROM cases WHERE video_id=? AND status='pendiente'", (video_id,)):
            shutil.rmtree(config.EVIDENCE / f"caso_{r['id']:05d}", ignore_errors=True)
        c.execute("DELETE FROM cases WHERE video_id=? AND status='pendiente'", (video_id,))
        c.execute("UPDATE videos SET fps=?, frames=?, width=?, height=?, processed_at=?, n_motos=?, n_vehicles=? WHERE id=?",
                  (fps, tr["frames"], tr["width"], tr["height"], datetime.now().isoformat(timespec="seconds"),
                   len(res["motos"]), sum(1 for t in res["tracks"].values() if t["cls"] in config.VEHICLES), video_id))
    base_time = datetime.fromisoformat(v["recorded_at"]) if v and v["recorded_at"] else None

    plate_cache = {}
    n_new = 0
    for fd in sorted(res["findings"], key=lambda x: x["t"]):
        if (fd["track_id"], fd["rule_id"]) in kept:
            continue
        track = res["tracks"][fd["track_id"]]
        occ = next((e["count"] for e in track.get("events", []) if e["type"] == "occupants"), 0)
        case = {k: fd[k] for k in ("track_id", "rule_id", "rule_name", "kind", "article", "frame", "t",
                                   "explanation", "confidence", "bbox", "event")}
        case.update(video_id=video_id, intersection_id=v["intersection_id"] if v else None,
                    occurred_at=(base_time + timedelta(seconds=fd["t"])).isoformat(timespec="seconds")
                    if base_time else None)
        cid = db.insert_case(case)
        files, hashes, info = evidence.build(cid, video_id, track, fd, res_persons(res, tr), fps, occ)
        if fd["kind"] == "infraccion" and with_plates:
            if fd["track_id"] not in plate_cache:
                plate_cache[fd["track_id"]] = plates.read_plate(str(config.VIDEOS_WEB / f"{video_id}.mp4"), track)
            plate, pconf = plate_cache[fd["track_id"]]
        else:
            plate, pconf = None, 0.0
        desc = info["description"]
        verdict = None
        if vlm.available() and info.get("crop"):
            try:
                out = vlm.review(info["crop"], fd)
                desc = out.get("description") or desc
                verdict = json.dumps(out, ensure_ascii=False)
            except Exception as e:  # la IA en la nube es opcional
                progress(f"  (VLM no disponible: {e})")
        with db.conn() as c:
            c.execute("UPDATE cases SET evidence=?, hashes=?, plate=?, plate_conf=?, description=?, vlm_verdict=? WHERE id=?",
                      (json.dumps(files), json.dumps(hashes), plate, pconf, desc, verdict, cid))
        n_new += 1
        progress(f"  + caso {cid}: {fd['rule_name']} (moto #{fd['track_id']}, t={fd['t']}s)")

    save_overlay(video_id, tr, res)
    progress(f"[{video_id}] {len(res['motos'])} motos, {n_new} expedientes nuevos.")
    return {"motos": len(res["motos"]), "findings": len(res["findings"]), "new_cases": n_new}


def res_persons(res, tr):
    if "_persons" not in res:
        res["_persons"] = analysis.build_tracks(tr)[1]
    return res["_persons"]


def save_overlay(video_id: str, tr: dict, res: dict):
    """Datos compactos para dibujar las trayectorias en el panel web."""
    by_track = {}
    for fd in res["findings"]:
        by_track.setdefault(fd["track_id"], []).append(
            {"rule_id": fd["rule_id"], "name": fd["rule_name"], "kind": fd["kind"], "t": fd["t"]})
    tracks = {}
    for t in res["tracks"].values():
        if t["cls"] == "traffic light":
            continue
        tracks[t["id"]] = {
            "cls": t["cls"], "f": t["frames"], "b": [[round(v) for v in b] for b in t["boxes"]],
            "p": [[round(x, 4), round(y, 4)] for x, y in t["pts"]],
            "findings": by_track.get(t["id"], []),
            "events": t.get("events", []),
        }
    lights = res["lights"]
    out = {"video_id": video_id, "fps": tr["fps"], "step": tr["step"], "frames": tr["frames"],
           "width": tr["width"], "height": tr["height"], "tracks": tracks,
           "lights": {str(k): v for k, v in lights.items()}, "learned": res["learned"],
           "detected_lights": detected_lights(tr)}
    (config.TRACKS / f"{video_id}.overlay.json").write_text(json.dumps(out))


def detected_lights(tr):
    """Semáforos detectados por YOLO (para sugerir la zona del semáforo)."""
    W, H = tr["width"], tr["height"]
    best = {}
    for f, tid, c, cf, x1, y1, x2, y2 in tr["dets"]:
        if c == 9:
            k = (round(x1 / W, 1), round(y1 / H, 1))
            if k not in best or cf > best[k][0]:
                best[k] = (cf, [x1 / W, y1 / H, x2 / W, y2 / H])
    return [v[1] for v in sorted(best.values(), key=lambda v: -v[0])[:5]]
