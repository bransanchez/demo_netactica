"""Prepara la captura una vez para PostgreSQL y para el respaldo del runner."""
from datetime import datetime, timezone
import gzip
import json
import logging
from pathlib import Path
from uuid import UUID, uuid4

import db
from events import bus
from network_filter import filtrar_network_json, generar_network_summary, redactar_pii

logger = logging.getLogger(__name__)
CAPTURES_DIR = Path(__file__).with_name("captures")


def utc_now():
    return datetime.now(timezone.utc)


def _timestamp(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("Las fechas deben usar ISO 8601 con zona horaria.") from None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Las fechas deben usar ISO 8601 con zona horaria.")
    return value.astimezone(timezone.utc)


def _text(data, key, max_chars, *, required=False, redact=True):
    value = data.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > max_chars or (required and not value.strip()):
        raise ValueError(f"{key} debe ser texto de hasta {max_chars} caracteres.")
    value = value.strip()
    return redactar_pii(value) if redact else value


def prepare_case_execution(data):
    raw = data.get("network_capture")
    if not isinstance(raw, dict) or not isinstance(raw.get("requests"), list):
        raise ValueError("network_capture debe ser un objeto con un arreglo requests.")
    for key in ("requests", "console", "navigations", "websockets", "frames"):
        if key in raw and (
            not isinstance(raw[key], list) or any(not isinstance(item, dict) for item in raw[key])
        ):
            raise ValueError(f"network_capture.{key} debe ser un arreglo de objetos.")
    if "bodies" in raw and not isinstance(raw["bodies"], dict):
        raise ValueError("network_capture.bodies debe ser un objeto.")
    caso = _text(data, "caso", 200, required=True)
    resultado = data.get("resultado")
    if resultado not in ("PASSED", "FAILED"):
        raise ValueError("resultado debe ser PASSED o FAILED.")
    try:
        incoming_uuid = data.get("single_execution_uuid")
        execution_uuid = uuid4() if incoming_uuid is None else UUID(str(incoming_uuid))
    except ValueError:
        raise ValueError("single_execution_uuid debe ser un UUID válido.") from None
    inicio = _timestamp(data.get("inicio_utc", raw.get("started_at")))
    fin = _timestamp(data.get("fin_utc", raw.get("finished_at")))
    if inicio and fin and fin < inicio:
        raise ValueError("fin_utc debe ser posterior o igual a inicio_utc.")
    itinerary = _text(data, "itinerario", 200, redact=False) or _text(raw, "itinerario", 200, redact=False)
    capture = filtrar_network_json({
        **raw, "case_name": caso, "passed": resultado == "PASSED",
        "itinerario": itinerary,
        "started_at": inicio.isoformat() if inicio else None,
        "finished_at": fin.isoformat() if fin else None,
        "captured_at": (fin or utc_now()).isoformat(),
        "duration_ms": round((fin - inicio).total_seconds() * 1000, 3)
        if inicio is not None and fin is not None else raw.get("duration_ms"),
    })
    summary = generar_network_summary(capture)
    return {
        "single_execution_uuid": execution_uuid, "caso": caso, "resultado": resultado,
        "itinerario": summary["detected_itinerary"], "inicio_utc": inicio, "fin_utc": fin,
        "network_capture": capture, "network_summary": summary,
        "error_detail": _text(data, "error_detail", 10000),
    }


def persist_runner_execution(caso, succeeded, itinerary, inicio, fin, error, collector, execution_uuid):
    try:
        capture = collector.snapshot() if collector else {"requests": []}
        execution = prepare_case_execution({
            "single_execution_uuid": execution_uuid, "caso": caso,
            "resultado": "PASSED" if succeeded else "FAILED", "itinerario": itinerary,
            "inicio_utc": inicio, "fin_utc": fin, "error_detail": error,
            "network_capture": {**capture, "execution_mode": "selenium"},
        })
    except Exception as exc:
        logger.error("No se pudo preparar la captura de %s (%s)", caso, type(exc).__name__)
        bus.emit("info", message="No se pudo preparar la captura de red.")
        return
    try:
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
        backup = CAPTURES_DIR / f"{execution['single_execution_uuid']}.json.gz"
        temporary = backup.with_suffix(".tmp")
        try:
            with gzip.open(temporary, "wt", encoding="utf-8") as output:
                json.dump({
                    **execution["network_capture"], "single_execution_uuid": str(execution_uuid),
                    "network_summary": execution["network_summary"],
                }, output, ensure_ascii=False, allow_nan=False)
            temporary.replace(backup)
        finally:
            temporary.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        logger.warning("No se pudo escribir el respaldo %s (%s)", execution_uuid, type(exc).__name__)
        bus.emit("info", message="No se pudo escribir el respaldo de red.")
    try:
        db.save_case_execution(**execution)
        bus.emit("info", message=f"Captura guardada en el historial ({execution_uuid}).")
    except db.DatabaseUnavailable as exc:
        bus.emit("info", message=str(exc))
