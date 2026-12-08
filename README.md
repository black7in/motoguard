# MotoGuard AI — MVP

Sistema inteligente para la detección de infractores en motocicletas según el Código de Tránsito, con mapeo de infracciones y detección forense de mala conducción (Proyecto 45, UAGRM).

**Idea central:** la IA *percibe* (motos, personas, semáforo y trayectorias) y unas **reglas explícitas** basadas en el Código *deciden* si hubo infracción. Un agente humano valida cada caso. **No se entrena ningún modelo**: se usan modelos preentrenados (YOLO11 con COCO, ByteTrack y EasyOCR).

## Arquitectura

```
video ──► 1. Percepción (YOLO11 + ByteTrack)          motoguard/perception.py
            └─ data/tracks/<id>.json  (se ejecuta UNA vez por video)
      ──► 2. Modelo de la escena                       motoguard/scene.py
            ├─ dibujado/confirmado por el operador (config/scenes/<id>.json)
            └─ APRENDIDO: movimientos entrada→salida y campo de flujo (sentido por zona)
      ──► 3. Eventos + motor de reglas                 motoguard/analysis.py + config/rules.yaml
      ──► 4. Identificación: placa (OCR + votación) o descripción visual   motoguard/plates.py
      ──► 5. Mala conducción: PET (casi-accidentes), zigzag, maniobra atípica
      ──► 6. Registro forense: fotogramas, clip, SHA-256, rostros difuminados (SQLite)
      ──► 7. Panel web: mapa de calor, video anotado, validación, editor de escena, reglas, informe
```

Las reglas de `config/rules.yaml` combinan un **evento** con **condiciones**. Agregar una infracción es agregar una regla, y se puede volver a analizar un video sin ejecutar otra vez la red neuronal.

| Regla | Cómo se detecta |
|---|---|
| Cruce en rojo | La trayectoria cruza la línea de detención (en su sentido) con el semáforo en rojo hace ≥ 0,5 s |
| Giro prohibido / vuelta en U | Movimiento entrada→salida marcado como prohibido por el operador |
| Contramano | Movimiento opuesto al flujo **aprendido** en esa zona durante ≥ 1 s |
| Paso peatonal | La moto queda ≥ 1 s detenida dentro del polígono del paso peatonal |
| Acera | La moto circula ≥ 0,6 s dentro del polígono de la acera |
| Exceso de ocupantes | ≥ 3 personas asociadas a la moto en forma consistente (votación) |
| Conflicto (casi-accidente) | PET < 1 s con otro usuario en trayectorias que se cruzan |
| Zigzag / maniobra atípica | Cambios de rumbo alternados / movimiento casi nunca observado |

## Instalación (una sola vez)

Requiere Python 3.11+ y ffmpeg en el PATH.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## Uso

```powershell
# 1) procesar un video (percepción + análisis + expedientes)
.venv\Scripts\python -m motoguard.cli process data\videos\raw\mi_video.mp4 --id junin_mediodia --intersection int01 --recorded-at 2026-11-20T12:40:00

# 2) abrir el panel
.venv\Scripts\python -m motoguard.cli serve
#    -> http://127.0.0.1:8000
```

**Para la feria:** doble clic en `iniciar_demo.bat` (levanta el servidor y abre el navegador). Los videos de demostración ya están procesados en `data/`, así que el panel funciona sin conexión salvo el fondo del mapa (teselas de OpenStreetMap).

También se puede subir un video desde el panel (**Análisis de video → Subir video**).

**Para configurar una intersección nueva:** en la pestaña **Escena**, dibuje la línea de detención, el paso peatonal, la acera y la zona del semáforo (o configure el ciclo semafórico), y marque los movimientos prohibidos entre los que el sistema aprendió. Luego presione **Guardar y reanalizar**.

**Intersecciones del mapa:** se editan en `config/intersections.yaml`. Las coordenadas actuales son aproximadas.

### IA en la nube (opcional)

Si se define la variable `ANTHROPIC_API_KEY` (y se instala `anthropic`), se habilitan dos funciones:

- **Verificar con IA:** un modelo de visión-lenguaje revisa el caso y describe al infractor cuando no hay placa.
- **Crear regla en lenguaje natural:** convierte una descripción en español en una regla, que el operador revisa antes de activarla.

Sin la variable, todo lo demás funciona sin internet.

```powershell
$env:ANTHROPIC_API_KEY = "sk-ant-..."
.venv\Scripts\python -m motoguard.cli serve
```

## Limitaciones honestas del MVP

- **Videos de prueba:** son videos públicos (Pexels/Mixkit) mientras se graban los propios en Santa Cruz. En la escena de demostración, el semáforo es un **ciclo configurado** porque la cámara no ve el semáforo.
- **Placas:** se leen solo si la cámara está cerca; si no, el caso usa la descripción visual.
- **Casco:** no hay detector de casco preentrenado incluido; queda como mejora (regla R08 lista para usarse).
- **Artículos del Código:** están como «por precisar», hasta validarlos con la Unidad Operativa de Tránsito.
- **Rendimiento:** en una laptop sin GPU dedicada el análisis se hace de antemano (unos 3–8 FPS) y la demo reproduce el resultado.
