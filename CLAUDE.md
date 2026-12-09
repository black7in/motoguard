# MotoGuard AI — guía para Claude

MVP para feria (UAGRM): detección de infracciones de motocicletas en video de cámaras de tránsito de Santa Cruz de la Sierra. Documento de alcance: `docs/MotoGuard_AI_Documento_Final.pdf`. Responder al usuario en español.

## Principio de diseño
**La IA percibe, las reglas deciden.** YOLO11 (COCO, sin entrenamiento propio) + ByteTrack producen trayectorias; las infracciones se deciden con reglas explícitas en `config/rules.yaml`. Agregar una infracción = agregar una regla, no reentrenar.

## Entorno
- Windows. **Todo se instala y ejecuta dentro de `.venv`** — nunca pip global: `.venv\Scripts\python -m pip ...`.
- CPU only (torch cpu). La percepción tarda ~3-4 min por video de 30-45 s.
- ffmpeg debe estar en PATH (transcodificación y clips).
- La consola es cp1252: al imprimir texto con tildes/flechas desde scripts sueltos usar `PYTHONIOENCODING=utf-8` (el CLI ya reconfigura stdout a utf-8).

## Comandos
```powershell
.venv\Scripts\python -m motoguard.cli process data\videos\raw\X.mp4 --id X --intersection int01 [--name ..] [--recorded-at 2026-11-20T12:40:00] [--no-plates] [--force]
.venv\Scripts\python -m motoguard.cli reanalyze X [--no-plates]   # reaplica escena+reglas sin volver a correr YOLO (~2 min)
.venv\Scripts\python -m motoguard.cli serve [--port 8000]         # panel en http://127.0.0.1:8000
```
`iniciar_demo.bat` = lanzador de doble clic para la feria.
```powershell
.venv\Scripts\python -m motoguard.cli user admin [--password ..]   # crear operador / cambiar contraseña
```

## Login (motoguard/auth.py)
- Visitante (sin sesión): solo consulta; ve evidencia **anonimizada**. Operador (sesión): valida, sube videos, edita escena/reglas, ve originales.
- El middleware de `api.py` exige sesión para todo POST/PUT/DELETE en `/api/*` (salvo login/logout) y filtra `/data/*` con listas blancas (`PUBLIC_DATA`, `OPERATOR_DATA`); el resto de `data/` (p. ej. `motoguard.db`) da 404. Si se agrega un archivo servido nuevo, sumarlo a esas regex.
- Usuarios en la tabla `users` (PBKDF2). Si no hay usuarios se crea `admin` / `motoguard` (o `MOTOGUARD_ADMIN_PASSWORD`). Cookie firmada con `.motoguard_secret` (en la raíz, fuera de `data/`) o `MOTOGUARD_SECRET`.
- En el frontend: clases `admin-only` / `visitor-only` en `body.admin`.

## Despliegue (VPS `ssh MiWow`, Debian 12, compartido con un servidor de juego)
- `https://motoguardai.duckdns.org` (dominio principal; `motoguard.miwow.duckdns.org` es alias, mismo certificado) → Apache (`/etc/apache2/sites-available/motoguard*.conf`, certbot) → `127.0.0.1:8100`.
- Código en `/home/miwow/motoguard` con su propio `.venv` (torch CPU). Servicio systemd `motoguard` (CPUQuota 400 %, MemoryMax 6G, Nice 10).
- Desplegar: `git push` en local y luego `ssh MiWow 'cd ~/motoguard && git pull --ff-only && sudo systemctl restart motoguard'` (si cambia `requirements.txt`, antes `.venv/bin/pip install -r requirements.txt`). `data/`, `.venv` y `.motoguard_secret` del VPS no están en git. La BD del VPS es independiente de la local: no sobrescribirla sin preguntar (tiene la contraseña real de admin y las validaciones).

## Estructura
- `motoguard/perception.py` — transcodifica a H.264 web (`data/videos/web/`) y corre YOLO11s+ByteTrack a ~15 fps → `data/tracks/<id>.json`.
- `motoguard/scene.py` — escena por video (`config/scenes/<id>.json`: línea de detención, pasos peatonales, aceras, semáforo roi|schedule, movimientos prohibidos), aprendizaje de movimientos y campo de flujo.
- `motoguard/analysis.py` — tracks, eventos por moto (cross_stop_line, zone_dwell, movement, wrong_way, occupants, helmet, zigzag, conflict/PET), motor de reglas y explicaciones.
- `motoguard/evidence.py` — expediente por caso en `data/evidence/caso_XXXXX/` (antes/durante/después, anonimizadas, recorte, clip) con SHA-256.
- `motoguard/helmet.py` (casco, onnxruntime), `motoguard/plates.py` (EasyOCR, formato boliviano), `motoguard/vlm.py` (Claude API opcional, requiere `ANTHROPIC_API_KEY`).
- `motoguard/pipeline.py` (orquestación), `motoguard/db.py` (SQLite `data/motoguard.db`), `motoguard/api.py` (FastAPI), `motoguard/cli.py`.
- `web/` — SPA vanilla JS + Leaflet (Mapa, Análisis de video, Validación, Escena, Reglas, Informe).
- `config/intersections.yaml` — cámaras con coordenadas aproximadas.

## Convenciones / cuidados
- Coordenadas de geometría normalizadas 0..1; punto de suelo = centro inferior de la caja.
- `reanalyze` borra casos **pendientes** y su evidencia, conserva los revisados (confirmado/descartado).
- Tras tocar umbrales en `analysis.py`, hacer un dry-run con `analysis.analyze(id, perception.load(id))` antes de reanalizar.
- Repo: https://github.com/black7in/motoguard (público, rama `main`). `data/`, `*.pt`, `.venv`, `.env`, `*.db`, `.motoguard_secret` y `docs/Proy-47-Credencial.pdf` están en `.gitignore`: no subir secretos, contraseñas ni datos personales.
- Tras editar `web/app.js`: `node --check web/app.js`. leaflet.heat tiene un parche que evita redibujar con el mapa oculto.

## Limitaciones conocidas (ser honesto en la demo)
- El semáforo de `saigon_centro` es un ciclo simulado y la línea de detención es virtual.
- Casco (R08): clasificador ONNX preentrenado (`motoguard/helmet.py`, modelo en `models/helmet/classifier.onnx`, no versionado: ver `models/helmet/LEEME.txt`; resultado cacheado en `data/tracks/<id>.helmet.json`, borrarlo para recalcular). Entrenado en Myanmar: confunde cascos oscuros, por eso vota en varios fotogramas y todo caso pasa por validación. Placas: activas por defecto (formato boliviano); con los videos de prueba (Vietnam) siempre dan "no legible".
- Artículos del Código Nacional de Tránsito figuran "por precisar".
