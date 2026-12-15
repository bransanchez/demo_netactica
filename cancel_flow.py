"""Flujo Selenium para cancelar un itinerario existente."""
import base64
import logging
import os
import time
import traceback

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    ElementNotInteractableException,
    StaleElementReferenceException,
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
    "Abrir itinerarios",
    "Buscar itinerario",
    "Abrir itinerario",
    "Cancelar itinerario",
    "Aceptar aviso de cancelación",
]

CANCELLATION_SUCCESS_XPATH = (
    "//*[normalize-space(.)='Cancelada' "
    "or normalize-space(.)='Cancelado' "
    "or normalize-space(.)='Se ha cancelado la reserva.']"
)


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


def guardar_debug(driver, nombre):
    frame_path = None
    try:
        frame_path = driver.execute_script("""
            return (function () {
                var path = [];
                var win = window;
                while (win !== win.top) {
                    var frame = win.frameElement;
                    if (!frame) break;
                    var siblings = Array.prototype.slice.call(
                        win.parent.document.querySelectorAll("iframe, frame")
                    );
                    path.unshift({
                        id: frame.id || "",
                        name: frame.name || "",
                        index: siblings.indexOf(frame)
                    });
                    win = win.parent;
                }
                return path;
            })();
        """) or []
    except Exception as exc:
        logging.warning("No se pudo identificar el frame para debug: %s", exc)
        try:
            frame_id = driver.execute_script(
                "return window.frameElement ? window.frameElement.id : null;"
            )
            if frame_id == config.FRAME_FLOW:
                frame_path = [
                    {"id": config.FRAME_TAB_1, "name": "", "index": 0},
                    {"id": config.FRAME_FLOW, "name": "", "index": 0},
                ]
            elif frame_id == config.FRAME_TAB_1:
                frame_path = [
                    {"id": config.FRAME_TAB_1, "name": "", "index": 0},
                ]
            elif frame_id is None:
                frame_path = []
        except Exception as fallback_exc:
            logging.warning(
                "No se pudo usar el fallback de frames: %s", fallback_exc
            )

    try:
        os.makedirs("debug", exist_ok=True)
        try:
            with open(
                os.path.join("debug", f"cancel_{nombre}_frame.html"),
                "w",
                encoding="utf-8",
            ) as debug_file:
                debug_file.write(driver.page_source)
        except Exception as exc:
            logging.warning("No se pudo guardar el HTML del frame: %s", exc)

        try:
            if not driver.save_screenshot(
                os.path.join("debug", f"cancel_{nombre}.png")
            ):
                logging.warning("No se pudo guardar la captura de %s", nombre)
        except Exception as exc:
            logging.warning("No se pudo guardar la captura de %s: %s", nombre, exc)

        try:
            if frame_path is None:
                logging.warning(
                    "Se omite el HTML principal de %s para preservar el frame actual",
                    nombre,
                )
            else:
                driver.switch_to.default_content()
                with open(
                    os.path.join("debug", f"cancel_{nombre}_top.html"),
                    "w",
                    encoding="utf-8",
                ) as debug_file:
                    debug_file.write(driver.page_source)
        except Exception as exc:
            logging.warning("No se pudo guardar el HTML principal: %s", exc)
    except Exception as exc:
        logging.warning("No se pudo preparar debug para %s: %s", nombre, exc)
    finally:
        if frame_path is not None:
            try:
                driver.switch_to.default_content()
                for frame in frame_path:
                    if frame["id"]:
                        locator = (By.ID, frame["id"])
                    elif frame["name"]:
                        locator = (By.NAME, frame["name"])
                    else:
                        frames = driver.find_elements(
                            By.CSS_SELECTOR, "iframe, frame"
                        )
                        driver.switch_to.frame(frames[frame["index"]])
                        continue
                    driver.switch_to.frame(driver.find_element(*locator))
            except Exception as exc:
                logging.warning("No se pudo restaurar el frame original: %s", exc)


def _go_to_reservas(driver):
    driver.switch_to.default_content()
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((
            By.XPATH,
            "//*[normalize-space(.)='Reservas' and @onclick "
            "and contains(concat(' ', normalize-space(@class), ' '), "
            "' TreeNode ')]",
        ))
    ).click()
    guardar_debug(driver, "reservas")


def _enter_itinerarios_frame(driver):
    driver.switch_to.default_content()

    def last_visible_tab_frame(active_driver):
        frames = active_driver.find_elements(
            By.CSS_SELECTOR, "iframe[id^='iframeTab_']"
        )
        for frame in reversed(frames):
            try:
                if frame.is_displayed():
                    return frame
            except StaleElementReferenceException:
                continue
        return False

    frame = WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        last_visible_tab_frame
    )
    driver.switch_to.frame(frame)
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.frame_to_be_available_and_switch_to_it((By.ID, config.FRAME_FLOW))
    )
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.visibility_of_element_located((
            By.XPATH,
            "//label[normalize-space(.)='N° de Itinerario:' "
            "or normalize-space(.)='N° de Itinerario']",
        ))
    )


def _xpath_literal(value):
    value = str(value)
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    return "concat(" + ", \"'\", ".join(
        f"'{part}'" for part in value.split("'")
    ) + ")"


def _first_visible(driver, locator):
    for element in driver.find_elements(*locator):
        try:
            if element.is_displayed():
                return element
        except StaleElementReferenceException:
            continue
    return False


def _search_itinerary(driver, itinerary):
    field_locator = (
        By.XPATH,
        "//label[normalize-space(.)='N° de Itinerario:' "
        "or normalize-space(.)='N° de Itinerario']/following::input[1]",
    )
    field = WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable(field_locator)
    )
    field.clear()
    field.send_keys(itinerary)
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((
            By.XPATH,
            "//*[self::button or self::a or self::input or @role='button']"
            "[normalize-space(.)='Buscar' or normalize-space(@value)='Buscar']",
        ))
    ).click()
    guardar_debug(driver, "busqueda_itinerario")


def _open_itinerary(driver, itinerary):
    title = _xpath_literal(f"Itinerario {itinerary}")
    title_locator = (By.XPATH, f"//*[normalize-space(.)={title}]")
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.visibility_of_element_located(title_locator)
    )
    guardar_debug(driver, "antes_cancelar")


def _cancel_itinerary(driver):
    previous_body = driver.find_element(By.TAG_NAME, "body")
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.element_to_be_clickable((
            By.XPATH,
            "//*[self::button or self::a or self::input or @role='button']"
            "[normalize-space(.)='Cancelar Itinerario' "
            "or normalize-space(@value)='Cancelar Itinerario']",
        ))
    ).click()
    return previous_body


def _read_reservation_status(driver):
    try:
        body_text = driver.find_element(By.TAG_NAME, "body").text
    except WebDriverException as exc:
        return f"no se pudo leer el estado ({exc})"
    states = [
        state for state in (
            "Se ha cancelado la reserva.",
            "Cancelada",
            "Cancelado",
            "Confirmada",
        )
        if state in body_text
    ]
    return ", ".join(states) if states else "sin texto de estado visible"


def _confirm_cancellation(driver, event_bus, previous_body):
    alert = WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        EC.alert_is_present()
    )
    alert.accept()
    cancelled_locator = (By.XPATH, CANCELLATION_SUCCESS_XPATH)
    try:
        WebDriverWait(driver, config.TIEMPO_ESPERA).until(
            lambda active_driver: (
                "recargada"
                if EC.staleness_of(previous_body)(active_driver)
                else "actualizada"
                if _first_visible(active_driver, cancelled_locator)
                else False
            )
        )
    except TimeoutException as exc:
        state = _read_reservation_status(driver)
        message = (
            "Cancelación: no se detectó la recarga ni el estado Cancelada; "
            f"estado leído: {state}"
        )
        event_bus.emit("info", message=message)
        raise TimeoutException(message) from exc
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        lambda active_driver: active_driver.execute_script(
            "return document.readyState"
        ) == "complete"
    )
    guardar_debug(driver, "cancelada")


def run_cancellation(driver, itinerary, log=None, capture=None, event_bus=bus):
    """Ejecuta la cancelación y cierra todos los navegadores utilizados."""
    drivers_to_close = [driver] if driver is not None else []
    network = None
    recorder = None
    current_step = None
    succeeded = False
    previous_body_before_cancel = None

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

    def cancel_itinerary():
        nonlocal previous_body_before_cancel
        previous_body_before_cancel = _cancel_itinerary(driver)

    def confirm_cancellation():
        if previous_body_before_cancel is None:
            raise RuntimeError("No se guardó el body antes de cancelar.")
        _confirm_cancellation(
            driver, event_bus, previous_body_before_cancel
        )

    def step(index, action, take_screenshot=True):
        nonlocal current_step
        current_step = index
        event_bus.emit("step", index=index, name=STEPS[index], status="running")
        event_bus.emit("info", message=f"Cancelación: {STEPS[index]}")
        action()
        screenshot = None
        if take_screenshot:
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

        network = NetworkCollector(
            driver,
            event_bus=event_bus,
            capture_browser=config.ENABLE_BROWSER_CONSOLE,
        )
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
            (login_if_needed, True),
            (lambda: _go_to_reservas(driver), True),
            (lambda: _enter_itinerarios_frame(driver), True),
            (lambda: _search_itinerary(driver, itinerary), True),
            (lambda: _open_itinerary(driver, itinerary), True),
            (cancel_itinerary, False),
            (confirm_cancellation, True),
        ]
        for index, (action, take_screenshot) in enumerate(actions):
            step(index, action, take_screenshot=take_screenshot)

        log(
            f"Cancelación: aviso aceptado y página actualizada "
            f"para itinerario {itinerary}"
        )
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
