"""Prueba de integración con PostgreSQL, Flask y, opcionalmente, Chrome."""
import argparse
import gzip
import json
from pathlib import Path
import random
import string
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import db
import execution_logs
import runner
from app import app
from execution_logs import prepare_case_execution

SECRETS = (
    "4111111111111111", "9876", "827", "persona@example.test", "secret-token-value",
    "secret-auth-value", "secret-cookie-value", "3005559071", "D9281828",
)
SUMMARY_KEYS = set("""
    total_requests duration_ms started_at finished_at hosts_count passed errors_total errors_netactica
    errors_external console_errors console_warnings first_error_at_ms failed_urls slowest
    slowest_document_ms slowest_xhr_ms avg_document_ms p95_ms pages_with_text page_markers
    has_error_page has_confirmation_page detected_itinerary top_console_messages navigations_count
    frames_used websockets_used
""".split())


def make_fixture(path):
    card, last4, cvv, email, token, auth, cookie, phone, document = SECRETS
    rng = random.Random(42)
    data = {
        "started_at": "2026-01-02T10:00:00.123456Z",
        "finished_at": "2026-01-02T10:00:02.123456Z",
        "requests": [
            {
                "url": f"https://qa.netactica.com/api/reservas?access_token={token}",
                "type": "Fetch", "method": "POST", "status": 502, "time_ms": 900, "start_ms": 100,
                "req_headers": {"Authorization": f"Bearer {auth}", "Cookie": f"sid={cookie}",
                                "Content-Type": "application/json"},
                "post_data": json.dumps({"CardNumber": card, "CVV": cvv, "last_4": last4,
                                         "documentNumber": document, "email": email, "phone": phone,
                                         "operation": "search"}),
                "response_body": {"access_token": token, "result": "upstream error"},
                "timing_ms": {"wait": 750},
            },
            {"url": "https://qa.netactica.com/resultado.html", "type": "Document", "status": 200,
             "time_ms": 300, "page_text": "<p>Confirmación de reserva. Itinerario: AB1234</p>"
             f"<script>const hidden = '{token}'</script>" + " Diagnóstico." * 450},
            {"url": "https://qa.netactica.com/api/state", "type": "XHR", "status": 200,
             "id": "xhr-1", "time_ms": 200},
            {"url": "https://upstream.example.test/service", "type": "XHR", "status": 500,
             "response_body": "cuerpo externo", "time_ms": 450},
            {"url": "https://qa.netactica.com/static/cover.png?v=1", "type": "Image",
             "body": "".join(rng.choices(string.ascii_letters + string.digits, k=60000)), "b64": True},
            {"url": "https://qa.netactica.com/api/binary", "type": "Fetch", "status": 200,
             "body_base64": True, "body": "QUJDRA=="},
        ],
        "bodies": {"xhr-1": {"body": json.dumps({"status": "ready", "access_token": token})}},
        "console": [
            {"level": "SEVERE", "message": f"Request failed for {email} password: test-password"},
            {"level": "WARNING", "message": f"CVV: {cvv}, last4={last4}, phone={phone}"},
        ],
        "navigations": [{"url": f"https://qa.netactica.com/confirm?token={token}", "parent_id": "f1"}],
        "websockets": [{"url": "wss://qa.netactica.com/socket", "payload": token}],
    }
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def exercise_db(raw, synthetic):
    execution_uuid = str(uuid4())
    payload = {
        "single_execution_uuid": execution_uuid, "caso": f"Prueba de captura {execution_uuid[:8]}",
        "resultado": "FAILED", "network_capture": raw,
    }
    if synthetic:
        payload["itinerario"] = "712345678"
    prepared = prepare_case_execution(payload)
    filtered = prepared["network_capture"]
    summary = prepared["network_summary"]
    raw_size = len(json.dumps(raw, ensure_ascii=False).encode())
    redacted = json.dumps(filtered, ensure_ascii=False)
    filtered_size = len(redacted.encode())
    assert set(summary) == SUMMARY_KEYS
    assert filtered_size < raw_size, (filtered_size, raw_size)
    assert all(secret not in redacted for secret in (*SECRETS, "test-password"))
    if synthetic:
        assert filtered_size < raw_size / 4
        assert summary["duration_ms"] == 2000
        assert summary["first_error_at_ms"] == 1000
        assert summary["total_requests"] == 5
        assert summary["errors_total"] == 2
        assert summary["errors_netactica"] == summary["errors_external"] == 1
        assert summary["pages_with_text"] == 1 and summary["has_confirmation_page"]
        assert len(filtered["requests"][1]["page_text"]) == 3000
        assert summary["detected_itinerary"] == payload["itinerario"]
        assert summary["started_at"] == "2026-01-02T10:00:00.123456+00:00"
        assert summary["finished_at"] == "2026-01-02T10:00:02.123456+00:00"
        assert db_test_capture_itinerary(raw) == "AB1234"
        with_card = prepare_case_execution({**payload, "itinerario": SECRETS[0]})
        assert SECRETS[0] not in json.dumps(with_card, default=str)
        assert summary["console_errors"] == summary["console_warnings"] == 1
        assert summary["frames_used"] and summary["websockets_used"]
        assert "response_body" not in filtered["requests"][-1]
        assert "ready" in filtered["requests"][2]["response_body"]
        assert "operation" in filtered["requests"][0]["request_body"]

    client = app.test_client()
    assert client.get("/visor").status_code == 200
    assert client.post("/api/executions", json={"network_capture": []}).status_code == 400
    assert client.post("/api/executions", data="{}").status_code == 415
    assert client.get(f"/api/executions/{uuid4()}/network").status_code == 404
    with patch("db.get_connection", side_effect=db.DatabaseUnavailable("Base de prueba no disponible.")):
        assert client.get("/api/executions").status_code == 503
        assert client.get("/").status_code == 200
    first = client.post("/api/executions", json=payload)
    assert first.status_code == 200, first.get_json()
    initial = first.get_json()
    payload["error_detail"] = "Error simulado de integración."
    second = client.post("/api/executions", json=payload)
    assert second.get_json() == initial
    listed = client.get("/api/executions").get_json()["executions"]
    row = next(item for item in listed if item["single_execution_uuid"] == execution_uuid)
    assert row["network_summary"] == summary
    assert "network_capture" not in row
    complete = client.get(f"/api/executions/{execution_uuid}").get_json()
    assert complete["error_detail"] == payload["error_detail"]
    assert complete["network_capture"]["requests"] == filtered["requests"]
    network = client.get(f"/api/executions/{execution_uuid}/network").get_json()
    assert network["network_summary"] == summary
    assert network["network_capture"] == complete["network_capture"]
    if synthetic:
        assert row["itinerario"] == complete["itinerario"] == payload["itinerario"]
        exercise_legacy_timing(prepared, client, execution_uuid)
    print(f"UUID {execution_uuid} | JSON {raw_size} → {filtered_size} bytes "
          f"({100 * (raw_size - filtered_size) / raw_size:.1f}% de reducción).")
    return payload["caso"]


def exercise_legacy_timing(prepared, client, execution_uuid):
    broken_timing = {
        "duration_ms": None, "started_at": "2026-01-02T10:00:[REDACTADO]+00:00",
        "finished_at": "2026-01-02T10:00:[REDACTADO]+00:00",
    }
    db.save_case_execution(**{
        **prepared,
        "network_summary": {**prepared["network_summary"], **broken_timing},
        "network_capture": {**prepared["network_capture"], **broken_timing},
    })
    try:
        rows = client.get("/api/executions").get_json()["executions"]
        row = next(item for item in rows if item["single_execution_uuid"] == execution_uuid)
        assert row["network_summary"] == prepared["network_summary"]
        network = client.get(f"/api/executions/{execution_uuid}/network").get_json()
        assert network["network_capture"] == prepared["network_capture"]
        assert network["network_summary"] == prepared["network_summary"]
    finally:
        db.save_case_execution(**prepared)


def db_test_capture_itinerary(raw):
    return prepare_case_execution({
        "caso": "Captura sin itinerario explícito", "resultado": "PASSED", "network_capture": raw,
    })["itinerario"]


def exercise_browser(case_name, fixture):
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from werkzeug.serving import make_server

    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with webdriver.Chrome(options=options) as driver:
            wait = WebDriverWait(driver, 15)
            driver.get(f"http://127.0.0.1:{server.server_port}/visor")
            button = wait.until(lambda d: next(
                (button for button in d.find_elements(By.CSS_SELECTOR, "#executions button")
                 if button.text == case_name), None
            ))
            button.click()
            assert driver.find_element(By.ID, "overview").is_displayed()
            driver.find_element(By.ID, "detail-button").click()
            wait.until(lambda d: d.find_element(By.ID, "technical").is_displayed())
            driver.find_element(By.ID, "overview-button").click()
            assert driver.find_element(By.ID, "overview").is_displayed()
            assert not driver.find_element(By.ID, "technical").is_displayed()

            with patch("db.get_connection", side_effect=db.DatabaseUnavailable("Prueba de desconexión.")):
                driver.get(f"http://127.0.0.1:{server.server_port}/visor")
                wait.until(lambda d: "Historial no disponible" in d.find_element(By.ID, "history-status").text)
                driver.find_element(By.ID, "file").send_keys(str(fixture.resolve()))
                wait.until(lambda d: d.find_element(By.ID, "execution").is_displayed())

            driver.get((ROOT / "visor_capturas.html").as_uri())
            driver.find_element(By.ID, "file").send_keys(str(fixture.resolve()))
            wait.until(lambda d: d.find_element(By.ID, "execution").is_displayed())
            driver.find_element(By.ID, "detail-button").click()
            wait.until(lambda d: d.find_element(By.ID, "technical").is_displayed())
            print("Chrome: navegación Resumen ↔ Detalle y apertura local .json.gz correctas.")
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def exercise_runner_failures(directory):
    with patch.object(execution_logs, "CAPTURES_DIR", Path(directory)), patch.object(
        runner, "build_driver", side_effect=RuntimeError("Chrome simulado sin conexión")
    ):
        for flow, name in ((runner.run_flow, "Aéreos"), (runner.run_hotel, "Hoteles")):
            execution_uuid = uuid4()
            flow(execution_uuid)
            row = db.get_case_execution(execution_uuid)
            assert row["resultado"] == "FAILED" and row["caso"] == name
            assert row["inicio_utc"] <= row["fin_utc"]
            assert row["network_summary"]["passed"] is False and row["network_capture"]["requests"] == []
            with gzip.open(Path(directory) / f"{execution_uuid}.json.gz", "rt", encoding="utf-8") as backup:
                assert json.load(backup)["network_summary"] == row["network_summary"]
    print("Aéreos y Hoteles: fallos simulados guardados en PostgreSQL y en el respaldo local.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", nargs="?", type=Path, help="Captura .json.gz opcional")
    parser.add_argument("--browser", action="store_true", help="Prueba también el visor en Chrome")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        sample = args.capture or Path(directory) / "synthetic.json.gz"
        if args.capture is None:
            make_fixture(sample)
        with gzip.open(sample, "rt", encoding="utf-8") as stream:
            raw = json.load(stream)
        # Consulta el esquema creado automáticamente antes de escribir.
        db.list_case_executions(limit=1)
        case_name = exercise_db(raw, synthetic=args.capture is None)
        if args.browser:
            exercise_browser(case_name, sample)
        exercise_runner_failures(directory)


if __name__ == "__main__":
    main()
