"""Flujo Selenium para cancelar un itinerario existente."""
import base64
import time
import traceback

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    ElementNotInteractableException,
    TimeoutException,
    WebDriverException,
)

import cancellation_state
import config
from events import bus
from network import NetworkCollector
from recorder import ScreenRecorder
import runner


STEPS = [
    "Iniciar sesión si hace falta",
    "Ir a Reservas",
    "Buscar itinerario",
    "Seleccionar cancelación",
    "Confirmar cancelación",
    "Verificar estado Cancelada",
]


def _driver_is_alive(driver):
    if driver is None:
        return False
    try:
        driver.title
        return True
    except (
        ElementClickInterceptedException,
        ElementNotInteractableException,
        TimeoutException,
    ):
        return False


def _session_is_authenticated(driver):
    try:
        driver.get(config.BASE_URL)
        WebDriverWait(driver, min(config.TIEMPO_ESPERA, 15)).until(
            lambda current: current.execute_script(
                "return document.readyState"
            ) == "complete"
        )
        if "Login.aspx" in driver.current_url:
            return False
        return not driver.find_elements(*runner.loc("login_user"))
    except WebDriverException:
        return False


def _go_to_reservas(driver):
    # TODO: selectores
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((By.ID, "TODO_SELECTOR_RESERVAS"))
    ).click()


def _search_itinerary(driver, itinerary):
    # TODO: selectores
    field = WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.presence_of_element_located((By.ID, "TODO_SELECTOR_ITINERARIO"))
    )
    field.clear()
    field.send_keys(itinerary)
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((By.ID, "TODO_SELECTOR_BUSCAR"))
    ).click()


def _select_and_cancel(driver):
    # TODO: selectores
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((By.ID, "TODO_SELECTOR_RESULTADO"))
    ).click()
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((By.ID, "TODO_SELECTOR_CANCELAR"))
    ).click()


def _confirm_cancellation(driver):
    # TODO: selectores
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((By.ID, "TODO_SELECTOR_CONFIRMAR"))
    ).click()


def _verify_cancelled(driver):
    # TODO: selectores
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.text_to_be_present_in_element(
            (By.ID, "TODO_SELECTOR_ESTADO"), "Cancelada"
        )
    )


def run_cancellation(driver, itinerary, log=None, capture=None, event_bus=bus):
    """Ejecuta la cancelación y cierra todos los navegadores utilizados."""
    drivers_to_close = [driver] if driver is not None else []
    network = None
    recorder = None
    current_step = None
    succeeded = False

    def emit_log(message):
        event_bus.emit("info", message=message)

    log = log or emit_log

    def take_screenshot(active_driver):
        png = active_driver.get_screenshot_as_png()
        return base64.b64encode(png).decode() if png else None

    capture = capture or take_screenshot

    def wait_for_element(active_driver, key, timeout=None):
        duration = timeout or config.TIEMPO_ESPERA
        return WebDriverWait(active_driver, duration).until(
            EC.presence_of_element_located(runner.loc(key))
        )

    def safe_click(active_driver, key):
        element = wait_for_element(active_driver, key)
        try:
            WebDriverWait(active_driver, 10).until(
                EC.element_to_be_clickable(runner.loc(key))
            ).click()
        except WebDriverException:
            active_driver.execute_script(
                "arguments[0].scrollIntoView(true);", element
            )
            time.sleep(1)
            active_driver.execute_script("arguments[0].click();", element)
        time.sleep(1)

    def login_if_needed():
        if needs_login:
            log("Cancelación: iniciando sesión en un navegador nuevo")
            runner.login_netactica(
                driver,
                lambda key: wait_for_element(driver, key),
                lambda key: safe_click(driver, key),
            )
        else:
            log("Cancelación: reutilizando la sesión de Netactica")

    def step(index, action):
        nonlocal current_step
        current_step = index
        event_bus.emit("step", index=index, name=STEPS[index], status="running")
        action()
        screenshot = None
        try:
            screenshot = capture(driver)
        except Exception as exc:
            log(f"No se pudo tomar captura en el paso {index}: {exc}")
        event_bus.emit(
            "step", index=index, name=STEPS[index],
            status="ok", screenshot=screenshot
        )

    try:
        event_bus.emit("reset", steps=STEPS)
        needs_login = not (
            cancellation_state.REUSAR_SESION
            and _driver_is_alive(driver)
            and _session_is_authenticated(driver)
        )
        if needs_login:
            driver = runner.build_driver()
            drivers_to_close.append(driver)

        network = NetworkCollector(driver, event_bus=event_bus)
        network.start()

        def visible_window_rect(active_driver):
            rect = active_driver.get_window_rect()
            if rect.get("width", 0) > 100 and rect.get("height", 0) > 100:
                return rect
            return False

        rect = WebDriverWait(driver, 10).until(visible_window_rect)
        time.sleep(1.5)
        rect = driver.get_window_rect()
        if rect.get("width", 0) <= 100 or rect.get("height", 0) <= 100:
            raise RuntimeError("La ventana de Chrome no tiene un tamaño capturable.")
        capture_bbox = {
            "left": rect["x"], "top": rect["y"],
            "width": rect["width"], "height": rect["height"],
        }

        recorder = ScreenRecorder(
            filename=f"cancelacion_{int(time.time())}",
            fps=6,
            bbox=capture_bbox,
        )
        recorder.start()
        event_bus.emit("recording_started")

        actions = [
            login_if_needed,
            lambda: _go_to_reservas(driver),
            lambda: _search_itinerary(driver, itinerary),
            lambda: _select_and_cancel(driver),
            lambda: _confirm_cancellation(driver),
            lambda: _verify_cancelled(driver),
        ]
        for index, action in enumerate(actions):
            step(index, action)

        log(f"Cancelación: itinerario {itinerary} verificado como Cancelada")
        event_bus.emit("done", ok=True)
        succeeded = True
    except Exception as exc:
        if current_step is not None:
            event_bus.emit(
                "step", index=current_step, name=STEPS[current_step],
                status="error", error=str(exc)
            )
        log(f"Cancelación: error -> {exc}")
        event_bus.emit("done", ok=False, error=traceback.format_exc())
    finally:
        if recorder:
            try:
                recorder.stop()
                video_url = recorder.get_video_url()
            except Exception as exc:
                log(f"No se pudo finalizar la grabación: {exc}")
                video_url = None
            event_bus.emit("recording_stopped", video_url=video_url)

        if network:
            network.stop()
            if network.ident is not None:
                network.join(timeout=5)
            if network.is_alive():
                log("El colector de red no se detuvo dentro del tiempo esperado.")

        seen_drivers = set()
        for active_driver in reversed(drivers_to_close):
            if active_driver is None or id(active_driver) in seen_drivers:
                continue
            seen_drivers.add(id(active_driver))
            try:
                active_driver.quit()
            except WebDriverException as exc:
                log(f"No se pudo cerrar el navegador: {exc}")

    return succeeded


def cancelar_reserva(itinerario, driver=None, log=None, capture=None, event_bus=bus):
    """Alias compatible para iniciar el flujo con un driver opcional."""
    return run_cancellation(
        driver, itinerario, log=log, capture=capture, event_bus=event_bus
    )
