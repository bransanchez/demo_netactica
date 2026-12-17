"""API del historial y del detalle técnico."""
import os

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

import db
from execution_logs import prepare_case_execution

api = Blueprint("executions", __name__, url_prefix="/api/executions")


@api.after_request
def response_headers(response):
    response.headers["Cache-Control"] = "no-store"
    origins = {item.strip() for item in os.getenv("NETWORK_API_ORIGINS", "").split(",") if item.strip()}
    response.vary.add("Origin")
    origin = request.headers.get("Origin")
    if origin and origin in origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


@api.errorhandler(db.DatabaseUnavailable)
def database_unavailable(exc):
    return jsonify(error=str(exc)), 503


@api.errorhandler(RequestEntityTooLarge)
def too_large(_exc):
    return jsonify(error="La ejecución supera el límite de 32 MiB."), 413


@api.post("")
def save_execution():
    request.max_content_length = 32 * 1024 * 1024
    if not request.is_json:
        return jsonify(error="Envía el cuerpo con Content-Type application/json."), 415
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError("El cuerpo debe ser un objeto JSON válido.")
        execution = prepare_case_execution(data)
    except RecursionError:
        return jsonify(error="La captura contiene demasiados niveles anidados."), 400
    except OverflowError:
        return jsonify(error="Valor numérico fuera de rango."), 400
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(**db.save_case_execution(**execution)), 200


@api.get("")
def list_executions():
    try:
        limit = int(request.args.get("limit", 50))
        offset = int(request.args.get("offset", 0))
        if not 1 <= limit <= 200 or not 0 <= offset <= 2**31 - 1:
            raise ValueError
    except ValueError:
        return jsonify(error="Usa limit entre 1 y 200 y offset entre 0 y 2147483647."), 400
    return jsonify(executions=db.list_case_executions(limit, offset))


@api.get("/<uuid:execution_uuid>")
def read_execution(execution_uuid):
    row = db.get_case_execution(execution_uuid)
    if row is None:
        return jsonify(error="Ejecución inexistente."), 404
    return jsonify(row)


@api.get("/<uuid:execution_uuid>/network")
def read_network(execution_uuid):
    row = db.get_network_capture(execution_uuid)
    if row is None:
        return jsonify(error="Ejecución inexistente."), 404
    return jsonify(row)
