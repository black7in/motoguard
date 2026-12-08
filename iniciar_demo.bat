@echo off
cd /d "%~dp0"
echo Iniciando MotoGuard AI en http://127.0.0.1:8000 ...
start "" http://127.0.0.1:8000
.venv\Scripts\python -m motoguard.cli serve
pause
