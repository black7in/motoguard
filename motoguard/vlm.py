"""IA en la nube OPCIONAL (modelo de visión-lenguaje Claude).

* review(): verifica un caso con el recorte de la escena y describe al
  infractor (útil cuando la placa no es legible).
* rule_from_text(): convierte una infracción descrita en español en una
  regla del motor (que el operador revisa antes de activarla).

Si no hay ANTHROPIC_API_KEY (o el paquete `anthropic`), todo el sistema
funciona igual sin esta parte.
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

MODEL = os.environ.get("MOTOGUARD_CLAUDE_MODEL", "claude-opus-5-5")
_client = None


def available() -> bool:
    if os.environ.get("MOTOGUARD_VLM", "1") == "0" or not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
        return True
    except ImportError:
        return False


def client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()
    return _client


def _ask(content: list, max_tokens: int = 2000) -> str:
    resp = client().beta.messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        output_config={"effort": "low"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": content}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("el modelo declinó la solicitud")
    return "".join(b.text for b in resp.content if b.type == "text")


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("respuesta sin JSON")
    return json.loads(m.group(0))


def review(image_path: Path, finding: dict) -> dict:
    data = base64.standard_b64encode(Path(image_path).read_bytes()).decode()
    prompt = (
        "Eres el verificador de un sistema de control de tránsito. La imagen es un recorte de una "
        "cámara de una intersección y muestra una motocicleta señalada por el sistema.\n"
        f"Hallazgo automático: {finding['rule_name']}. Explicación: {finding['explanation']}\n\n"
        "Responde SOLO con un JSON con estas claves:\n"
        '{"verdict": "confirma" | "duda" | "descarta", "reason": "<una frase sobre lo que se ve>", '
        '"description": "<descripción del vehículo y ocupantes para identificarlo sin placa: color de la moto, '
        'vestimenta, casco, caja o mochila de reparto y empresa si se lee>", "occupants": <número o null>, '
        '"helmets_missing": <número o null>}\n'
        "No identifiques personas por su rostro; describe solo vehículo y vestimenta."
    )
    out = _json(_ask([
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}},
        {"type": "text", "text": prompt},
    ]))
    return out


RULE_SCHEMA_HELP = """
Eventos disponibles y sus datos:
- cross_stop_line: line (texto), light (red|yellow|green|unknown), red_elapsed (s)
- zone_dwell: zone_type (crosswalk|sidewalk), zone (texto), duration (s), stopped (s), light
- movement: movement (p.ej. "S→E"; lados N,S,E,O del cuadro), prohibited (bool), uturn (bool), rare (bool), frequency
- wrong_way: duration (s)
- occupants: count, support (0..1)
- helmet: without (número de ocupantes sin casco)
- conflict: pet (s), other_cls (person|car|motorcycle|bus|truck)
- zigzag: changes
Condiciones: clave: valor (igual), min_<dato>: valor, max_<dato>: valor, clave: [lista].
"""


def rule_from_text(text: str, existing_ids: list[str]) -> dict:
    prompt = (
        "Convierte la siguiente infracción de tránsito descrita en español en UNA regla para el motor "
        "de reglas de MotoGuard AI.\n" + RULE_SCHEMA_HELP +
        f"\nIDs ya usados: {', '.join(existing_ids)}. Usa un id nuevo con prefijo U (U01, U02...).\n"
        "Responde SOLO con JSON: {\"id\", \"name\", \"kind\": \"infraccion\"|\"conducta\", \"article\", "
        "\"event\", \"conditions\": {...}, \"enabled\": false, \"note\": \"<qué supuestos hiciste>\"}.\n"
        "Si la infracción necesita datos que el sistema no observa, dilo en note.\n\n"
        f"Infracción: {text}"
    )
    return _json(_ask([{"type": "text", "text": prompt}]))
