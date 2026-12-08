"""Línea de comandos de MotoGuard AI.

  python -m motoguard.cli process data/videos/raw/x.mp4 --id x --intersection int01 [--recorded-at 2026-11-20T12:40:00]
  python -m motoguard.cli reanalyze x
  python -m motoguard.cli serve [--host 127.0.0.1] [--port 8000]
  python -m motoguard.cli user admin [--password ...]   # crear operador / cambiar contraseña
"""
import argparse
from pathlib import Path


def main():
    import sys
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="motoguard")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("process", help="percepción + análisis + expedientes")
    p.add_argument("video")
    p.add_argument("--id", required=True)
    p.add_argument("--intersection", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--recorded-at", default=None)
    p.add_argument("--force", action="store_true", help="volver a ejecutar la red neuronal")
    p.add_argument("--no-plates", action="store_true", help="omitir la lectura de placas (más rápido)")
    r = sub.add_parser("reanalyze", help="reaplicar escena y reglas sin volver a detectar")
    r.add_argument("id")
    r.add_argument("--no-plates", action="store_true")
    s = sub.add_parser("serve", help="iniciar el panel web")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--host", default="127.0.0.1")
    u = sub.add_parser("user", help="crear un operador o cambiar su contraseña")
    u.add_argument("username")
    u.add_argument("--password", help="si se omite, se pide por teclado")
    a = ap.parse_args()

    if a.cmd == "user":
        import getpass
        from . import auth
        pw = a.password or getpass.getpass(f"Nueva contraseña para {a.username}: ")
        if len(pw) < 6:
            sys.exit("La contraseña debe tener al menos 6 caracteres.")
        auth.set_user(a.username, pw)
        print(f"Contraseña de '{a.username}' guardada.")
        return

    from . import pipeline
    if a.cmd == "process":
        pipeline.process(Path(a.video), a.id, a.intersection, a.name, a.recorded_at, force_perception=a.force,
                         with_plates=not a.no_plates)
    elif a.cmd == "reanalyze":
        pipeline.reanalyze(a.id, with_plates=not a.no_plates)
    else:
        import uvicorn
        # proxy_headers: detrás de Apache (HTTPS) para marcar la cookie de sesión como segura
        uvicorn.run("motoguard.api:app", host=a.host, port=a.port, proxy_headers=True,
                    forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    main()
