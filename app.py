"""Servidor de la página en vivo. Uso: python app.py -> http://localhost:5000"""
import threading
import traceback
from flask import Flask, Response, render_template, jsonify, send_from_directory
from execution_api import api
from events import bus
from events import EventBus
import cancellation_state
import cancel_flow
import runner
from pathlib import Path

app = Flask(__name__, static_folder="static")
app.register_blueprint(api)
state = {"running": False, "cancel_running": False, "cancel_started_itinerary": None}
state_lock = threading.RLock()
cancel_bus = EventBus()

# Directorio de grabaciones
RECORDINGS_DIR = Path(__file__).parent / "static" / "recordings"
RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/visor")
def capture_viewer():
    return send_from_directory(app.root_path, "visor_capturas.html")


@app.get("/cancelar")
def cancel_page():
    return render_template("index.html")


def _event_stream(event_bus):
    return Response(event_bus.stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/stream")
def stream():
    return _event_stream(bus)


@app.get("/cancelar/stream")
def cancel_stream():
    return _event_stream(cancel_bus)


def _latest_paid_itinerary():
    with bus.cond:
        for event in reversed(bus.events):
            if event.get("type") == "pago_completado":
                return event.get("itinerario")
    return None


@app.get("/pago_status")
def payment_status():
    itinerary = _latest_paid_itinerary()
    return jsonify(available=bool(itinerary), itinerario=itinerary)


def _start_main_flow(flow):
    with state_lock:
        if state["running"] or state["cancel_running"]:
            return jsonify(ok=False, error="Ya hay una ejecución en curso"), 409

        cancellation_state.close_retained_session()
        state["running"] = True

        def job():
            try:
                flow()
            finally:
                with state_lock:
                    state["running"] = False

        thread = threading.Thread(target=job, daemon=True)
        try:
            thread.start()
        except Exception:
            state["running"] = False
            raise
    return jsonify(ok=True)


@app.post("/run")
def run():
    return _start_main_flow(runner.run_flow)


@app.post("/run_hotel")
def run_hotel():
    return _start_main_flow(runner.run_hotel)


@app.post("/cancelar/iniciar")
def start_cancellation():
    itinerary = _latest_paid_itinerary()
    if not itinerary:
        return jsonify(ok=False, error="No hay un pago confirmado para cancelar"), 409

    with state_lock:
        if state["cancel_started_itinerary"] == itinerary:
            return jsonify(ok=True, already_started=True)
        retained = cancellation_state.get_retained_session()
        if state["running"] and retained is None:
            return jsonify(ok=False, error="El flujo principal aún no terminó"), 409
        if state["cancel_running"]:
            return jsonify(ok=False, error="Ya hay una cancelación en curso"), 409

        state["cancel_running"] = True
        state["cancel_started_itinerary"] = itinerary

        def job():
            driver = None
            try:
                candidate = cancellation_state.get_retained_session()
                if candidate:
                    candidate.flow_thread.join()
                    taken = cancellation_state.take_retained_session()
                    if taken:
                        if taken.itinerary == itinerary:
                            driver = taken.driver
                        else:
                            taken.driver.quit()
                cancel_flow.run_cancellation(driver, itinerary, event_bus=cancel_bus)
            except Exception as exc:
                cancel_bus.emit("info", message=f"Cancelación: error -> {exc}")
                cancel_bus.emit("done", ok=False, error=traceback.format_exc())
            finally:
                with state_lock:
                    state["cancel_running"] = False

        thread = threading.Thread(target=job, daemon=True)
        try:
            thread.start()
        except Exception:
            state["cancel_running"] = False
            state["cancel_started_itinerary"] = None
            raise
    return jsonify(ok=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
