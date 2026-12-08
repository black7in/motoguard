"""Módulo 7 - Servicio web (FastAPI) para el panel de MotoGuard AI."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, UploadFile, Form
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import analysis, auth, config, db, pipeline, scene as scene_mod, vlm

app = FastAPI(title="MotoGuard AI")
WEB = config.ROOT / "web"
JOBS: dict[str, dict] = {}

app.mount("/data", StaticFiles(directory=config.DATA), name="data")
app.mount("/static", StaticFiles(directory=WEB), name="static")

if auth.ensure_admin():
    print(f"[MotoGuard] Usuario '{auth.DEFAULT_USER}' creado con la contraseña por defecto "
          f"'{auth.DEFAULT_PASSWORD}'. Cámbiela con: python -m motoguard.cli user {auth.DEFAULT_USER}")

# ----------------------------------------------------------- control de acceso
# Archivos de data/ que puede ver cualquiera (sin rostros) y los que solo ve el operador.
PUBLIC_DATA = re.compile(r"^/data/(videos/web/[\w-]+\.mp4|tracks/[\w-]+\.jpg|evidence/caso_\d+/\w+_anonimo\.jpg)$")
OPERATOR_DATA = re.compile(r"^/data/evidence/caso_\d+/(antes|durante|despues|recorte)\.jpg$|^/data/evidence/caso_\d+/clip\.mp4$")
OPEN_POSTS = {"/api/login", "/api/logout"}


def current_user(request: Request) -> str | None:
    return auth.user_from_token(request.cookies.get(auth.COOKIE))


@app.middleware("http")
async def access_control(request: Request, call_next):
    path, method = request.url.path, request.method
    if path.startswith("/data/"):
        if not PUBLIC_DATA.match(path):
            if not OPERATOR_DATA.match(path):
                return JSONResponse({"detail": "No encontrado"}, status_code=404)   # p. ej. la base de datos
            if not current_user(request):
                return JSONResponse({"detail": "Inicie sesión como operador"}, status_code=401)
    elif path.startswith("/api/") and method not in ("GET", "HEAD", "OPTIONS") and path not in OPEN_POSTS:
        if not current_user(request):
            return JSONResponse({"detail": "Inicie sesión como operador para hacer cambios"}, status_code=401)
    return await call_next(request)


@app.get("/", response_class=HTMLResponse)
def index():
    return (WEB / "index.html").read_text(encoding="utf-8")


class Login(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    if not auth.authenticate(body.username.strip(), body.password):
        time.sleep(1)   # frena los intentos de adivinar la contraseña
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    response.set_cookie(auth.COOKIE, auth.make_token(body.username.strip()), max_age=auth.SESSION_HOURS * 3600,
                        httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return _me(body.username.strip())


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"user": None}


def _me(user: str | None) -> dict:
    return {"user": user, "default_password": bool(user) and auth.using_default_password()}


@app.get("/api/me")
def me(request: Request):
    return _me(current_user(request))


# ------------------------------------------------------------- consultas
@app.get("/api/status")
def status():
    return {"vlm": vlm.available(), "model": vlm.MODEL if vlm.available() else None, "jobs": JOBS}


@app.get("/api/intersections")
def intersections():
    pipeline.sync_intersections()
    with db.conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM intersections")]
        for r in rows:
            r["videos"] = [dict(v) for v in c.execute("SELECT * FROM videos WHERE intersection_id=?", (r["id"],))]
            r["stats"] = {s["status"]: s["n"] for s in c.execute(
                "SELECT status, COUNT(*) n FROM cases WHERE intersection_id=? GROUP BY status", (r["id"],))}
            r["by_rule"] = [dict(s) for s in c.execute(
                "SELECT rule_name, kind, COUNT(*) n FROM cases WHERE intersection_id=? AND status!='descartado' "
                "GROUP BY rule_name, kind ORDER BY n DESC", (r["id"],))]
    return rows


@app.get("/api/videos")
def videos():
    with db.conn() as c:
        return [dict(v) for v in c.execute("SELECT v.*, i.name AS intersection_name FROM videos v "
                                           "LEFT JOIN intersections i ON i.id=v.intersection_id ORDER BY v.id")]


@app.get("/api/videos/{video_id}/overlay")
def overlay(video_id: str):
    p = config.TRACKS / f"{video_id}.overlay.json"
    if not p.exists():
        raise HTTPException(404, "Video sin analizar")
    return FileResponse(p, media_type="application/json")


@app.get("/api/cases")
def cases(status: str | None = None, video_id: str | None = None, kind: str | None = None):
    q, args = "SELECT c.*, i.name AS intersection_name FROM cases c LEFT JOIN intersections i ON i.id=c.intersection_id WHERE 1=1", []
    for col, val in (("c.status", status), ("c.video_id", video_id), ("c.kind", kind)):
        if val:
            q += f" AND {col}=?"
            args.append(val)
    q += " ORDER BY c.id DESC"
    with db.conn() as c:
        return [db.row(r) for r in c.execute(q, args)]


@app.get("/api/cases/{case_id}")
def case(case_id: int):
    with db.conn() as c:
        r = c.execute("SELECT c.*, i.name AS intersection_name FROM cases c LEFT JOIN intersections i "
                      "ON i.id=c.intersection_id WHERE c.id=?", (case_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    return db.row(r)


@app.get("/api/cases/{case_id}/verify")
def verify(case_id: int):
    """Recalcula la huella SHA-256 de cada archivo y la compara con la registrada."""
    from .evidence import sha256
    d = case(case_id)
    out = {}
    for k, rel in (d.get("evidence") or {}).items():
        p = config.DATA / rel
        out[k] = p.exists() and sha256(p) == d["hashes"].get(k)
    return {"ok": all(out.values()) if out else False, "files": out}


class Review(BaseModel):
    status: str  # confirmado | descartado | pendiente
    note: str | None = None


@app.post("/api/cases/{case_id}/review")
def review(case_id: int, body: Review):
    if body.status not in ("confirmado", "descartado", "pendiente"):
        raise HTTPException(400, "estado inválido")
    with db.conn() as c:
        c.execute("UPDATE cases SET status=?, reviewer_note=?, reviewed_at=? WHERE id=?",
                  (body.status, body.note, datetime.now().isoformat(timespec="seconds"), case_id))
    return case(case_id)


@app.post("/api/cases/{case_id}/vlm")
def run_vlm(case_id: int):
    if not vlm.available():
        raise HTTPException(400, "IA en la nube no configurada (falta ANTHROPIC_API_KEY)")
    d = case(case_id)
    crop = (d.get("evidence") or {}).get("recorte")
    if not crop:
        raise HTTPException(400, "El caso no tiene recorte")
    out = vlm.review(config.DATA / crop, d)
    with db.conn() as c:
        c.execute("UPDATE cases SET vlm_verdict=?, description=COALESCE(?, description) WHERE id=?",
                  (json.dumps(out, ensure_ascii=False), out.get("description"), case_id))
    return case(case_id)


@app.get("/api/stats")
def stats():
    with db.conn() as c:
        by_rule = [dict(r) for r in c.execute(
            "SELECT rule_id, rule_name, kind, COUNT(*) n FROM cases WHERE status!='descartado' GROUP BY rule_id ORDER BY n DESC")]
        by_status = {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM cases GROUP BY status")}
        by_int = [dict(r) for r in c.execute(
            "SELECT i.id, i.name, i.lat, i.lon, "
            "SUM(CASE WHEN c.kind='infraccion' AND c.status!='descartado' THEN 1 ELSE 0 END) infracciones, "
            "SUM(CASE WHEN c.kind='conducta' AND c.status!='descartado' THEN 1 ELSE 0 END) conductas, "
            "SUM(CASE WHEN c.status='confirmado' THEN 1 ELSE 0 END) confirmadas "
            "FROM intersections i LEFT JOIN cases c ON c.intersection_id=i.id GROUP BY i.id")]
        by_hour = [dict(r) for r in c.execute(
            "SELECT substr(occurred_at, 12, 2) AS hour, COUNT(*) n FROM cases "
            "WHERE occurred_at IS NOT NULL AND status!='descartado' GROUP BY hour ORDER BY hour")]
        motos = c.execute("SELECT COALESCE(SUM(n_motos),0) FROM videos").fetchone()[0]
    return {"by_rule": by_rule, "by_status": by_status, "by_intersection": by_int, "by_hour": by_hour,
            "motos_analizadas": motos}


# ----------------------------------------------------------- escena / reglas
@app.get("/api/scene/{video_id}")
def get_scene(video_id: str):
    return scene_mod.load_scene(video_id)


@app.put("/api/scene/{video_id}")
def put_scene(video_id: str, body: dict):
    scene_mod.save_scene(video_id, body)
    return {"ok": True}


@app.get("/api/rules")
def get_rules():
    return analysis.load_rules()


@app.put("/api/rules")
def put_rules(body: list[dict]):
    analysis.save_rules(body)
    return {"ok": True}


class NLRule(BaseModel):
    text: str


@app.post("/api/rules/from_text")
def rule_from_text(body: NLRule):
    if not vlm.available():
        raise HTTPException(400, "IA en la nube no configurada (falta ANTHROPIC_API_KEY)")
    rules = analysis.load_rules()
    return vlm.rule_from_text(body.text, [r["id"] for r in rules])


# --------------------------------------------------------------- trabajos
def _run_job(key: str, fn, *args, **kw):
    JOBS[key] = {"state": "running", "log": [], "started": datetime.now().isoformat(timespec="seconds")}

    def prog(msg):
        JOBS[key]["log"] = (JOBS[key]["log"] + [msg])[-40:]

    def work():
        try:
            JOBS[key]["result"] = fn(*args, progress=prog, **kw)
            JOBS[key]["state"] = "done"
        except Exception as e:  # noqa: BLE001
            JOBS[key]["state"] = "error"
            prog(f"ERROR: {e}")
    threading.Thread(target=work, daemon=True).start()


@app.post("/api/videos/{video_id}/reanalyze")
def reanalyze(video_id: str):
    _run_job(video_id, pipeline.reanalyze, video_id)
    return {"ok": True}


@app.post("/api/videos/upload")
async def upload(file: UploadFile, intersection_id: str = Form(...), name: str = Form(""),
                 recorded_at: str = Form("")):
    vid = re.sub(r"[^a-z0-9_]+", "_", Path(file.filename).stem.lower()).strip("_")[:40] or "video"
    dest = config.VIDEOS_RAW / f"{vid}{Path(file.filename).suffix.lower()}"
    dest.write_bytes(await file.read())
    _run_job(vid, pipeline.process, dest, vid, intersection_id, name or file.filename,
             recorded_at or None)
    return {"video_id": vid}


@app.get("/api/jobs/{key}")
def job(key: str):
    return JOBS.get(key, {"state": "none"})


@app.exception_handler(Exception)
async def errors(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=500)
