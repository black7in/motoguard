"""Rutas y parámetros globales de MotoGuard AI."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CONFIG = ROOT / "config"
SCENES = CONFIG / "scenes"
RULES_FILE = CONFIG / "rules.yaml"
MODELS = ROOT / "models"

VIDEOS_RAW = DATA / "videos" / "raw"
VIDEOS_WEB = DATA / "videos" / "web"
TRACKS = DATA / "tracks"
EVIDENCE = DATA / "evidence"
DB_FILE = DATA / "motoguard.db"

for p in (VIDEOS_RAW, VIDEOS_WEB, TRACKS, EVIDENCE, SCENES, MODELS):
    p.mkdir(parents=True, exist_ok=True)

# Clases COCO usadas por el detector preentrenado
COCO = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck", 9: "traffic light"}
VEHICLES = {"car", "bus", "truck", "motorcycle", "bicycle"}

DETECTOR_WEIGHTS = "yolo11s.pt"   # preentrenado COCO, se descarga solo
TARGET_FPS = 15                   # fotogramas analizados por segundo
IMG_SIZE = 960
