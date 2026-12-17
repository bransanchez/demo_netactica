"""Flujo Selenium: login -> reserva -> búsqueda -> selección -> datos -> pago."""
from calendar import monthrange
from datetime import date, timedelta
import os
import random
import re
import base64, traceback, time
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import ElementClickInterceptedException, ElementNotInteractableException, NoSuchElementException, TimeoutException

import config
import cancellation_state
from events import bus
from network import NetworkCollector
from recorder import ScreenRecorder
from execution_logs import persist_runner_execution, utc_now
from uuid import uuid4

BY = {"css": By.CSS_SELECTOR, "xpath": By.XPATH, "id": By.ID}


def leer_itinerario_confirmado(driver, timeout=30):
    try:
        driver.switch_to.default_content()
        driver.switch_to.frame(config.FRAME_TAB_1)
        driver.switch_to.frame(config.FRAME_FLOW)
        WebDriverWait(driver, timeout).until(
            lambda d: "realizado con" in d.find_element(By.TAG_NAME, "body").text
                      and "Aprobada" in d.find_element(By.TAG_NAME, "body").text
        )
        texto = driver.find_element(By.TAG_NAME, "body").text
        m = (re.search(r"TravelItineraryId:\s*(\d+)", texto)
             or re.search(r"Itinerario\s*(\d{5,})", texto))
        if m is None:
            bus.emit(
                "info",
                message=f"Confirmación sin itinerario; body (200 chars): {texto[:200]!r}"
            )
            return None
        return m.group(1)
    except TimeoutException:
        try:
            texto = driver.find_element(By.TAG_NAME, "body").text
        except NoSuchElementException:
            texto = ""
        bus.emit(
            "info",
            message=f"Timeout leyendo confirmación; body (200 chars): {texto[:200]!r}"
        )
        return None
    finally:
        driver.switch_to.default_content()
        driver.switch_to.frame(config.FRAME_TAB_1)
        driver.switch_to.frame(config.FRAME_FLOW)


def _get_confirmed_itinerary(driver):
    return leer_itinerario_confirmado(driver)


# ==========================================
# --- FUNCIÓN COMPARTIDA DE PAGO ---
# ==========================================
def llenar_pago_tarjeta(driver, esperar_elemento, click_seguro, config, frame_flow):
    bus.emit("info", message="Seleccionando Tarjeta de Crédito...")
    click_seguro("tab_tc")
    time.sleep(3) 

    # 1. Número de Tarjeta (TokenEx Iframe)
    bus.emit("info", message="Buscando campo de número de tarjeta...")
    try:
        iframe_num = WebDriverWait(driver, 15).until(EC.presence_of_element_located((By.XPATH, "//iframe[contains(@id, 'divTxtCardNumber')]")))
        driver.switch_to.frame(iframe_num)
        driver.execute_script("window.scrollBy(0, 200);")
        el_num = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.NAME, "cardNumber")))
        el_num.send_keys("4111111111111111")
        driver.switch_to.parent_frame()
    except Exception as e:
        bus.emit("info", message=f"❌ Error buscando número de tarjeta: {e}")
        driver.switch_to.parent_frame()

    bus.emit("info", message="Esperando validación de la tarjeta...")
    time.sleep(4) 

    # 2. Fecha de Vencimiento
    bus.emit("info", message="Seleccionando fecha de vencimiento...")
    try:
        driver.execute_script("window.scrollBy(0, 300);")
        time.sleep(1)
        
        select_mes = WebDriverWait(driver, 15).until(EC.presence_of_element_located(loc("tc_mes")))
        driver.execute_script("arguments[0].click();", select_mes)
        Select(select_mes).select_by_value("12")
        time.sleep(1)
        
        select_anio = WebDriverWait(driver, 15).until(EC.presence_of_element_located(loc("tc_anio")))
        driver.execute_script("arguments[0].click();", select_anio)
        Select(select_anio).select_by_value("30") # 2030
    except Exception as e:
        bus.emit("info", message=f"❌ Error seleccionando fecha: {e}")

    # 3. CVV (TokenEx Iframe)
    bus.emit("info", message="Buscando campo de CVV...")
    try:
        iframe_cvv = WebDriverWait(driver, 15).until(EC.presence_of_element_located((By.XPATH, "//iframe[contains(@id, 'divTxtCardCode')]")))
        driver.switch_to.frame(iframe_cvv)
        el_cvv = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.NAME, "Data")))
        el_cvv.send_keys("639")
        driver.switch_to.parent_frame()
    except Exception as e:
        bus.emit("info", message=f"❌ Error buscando CVV: {e}")
        driver.switch_to.parent_frame()

    time.sleep(1)
    
    def set_val_js(key, value):
        el = esperar_elemento(key)
        driver.execute_script("arguments[0].scrollIntoView(true);", el)
        time.sleep(0.5)
        driver.execute_script("""
            arguments[0].value = '';
            arguments[0].value = arguments[1];
            arguments[0].dispatchEvent(new Event('input', { bubbles: true }));
            arguments[0].dispatchEvent(new Event('change', { bubbles: true }));
            arguments[0].dispatchEvent(new Event('blur', { bubbles: true }));
        """, el, value)
        time.sleep(0.5)

    # 4. LLENAR DATOS DEL TITULAR (Arriba)
    bus.emit("info", message="Llenando datos del titular de la tarjeta...")
    try:
        driver.execute_script("window.scrollBy(0, 300);")
        time.sleep(1)
        
        set_val_js("tc_nombre", config.PAX_NOMBRE)
        set_val_js("tc_apellido", config.PAX_APELLIDO)
        set_val_js("tc_doc", config.PAX_DOC)
        set_val_js("tc_email", config.PAX_EMAIL)
        set_val_js("tc_telefono", config.PAX_TELEFONO)
            
    except Exception as e:
        bus.emit("info", message=f"❌ Error llenando datos del titular: {e}")

    # 5. LLENAR EL RESTO (Sección de abajo, excepto la fecha)
    bus.emit("info", message="Llenando dirección de facturación y otros datos...")
    try:
        set_val_js("tc_calle", "Calle 123")
        
        Select(esperar_elemento("tc_fiscal")).select_by_value("23") # Consumidor Final
        Select(esperar_elemento("tc_genero")).select_by_value("2")  # Masculino
        
        Select(esperar_elemento("tc_pais")).select_by_value("CO")
        time.sleep(3) 
        
        try:
            Select(esperar_elemento("tc_provincia")).select_by_index(1)
        except:
            pass
        time.sleep(3) 
        
        try:
            Select(esperar_elemento("tc_ciudad")).select_by_index(1)
        except:
            pass
            
    except Exception as e:
        bus.emit("info", message=f"❌ Error llenando dirección y otros datos: {e}")

    # 6. DAR CLIC EN EL CHECKBOX
    bus.emit("info", message="Copiando datos a la dirección de facturación (Checkbox)...")
    try:
        chk = esperar_elemento("tc_check_copiar")
        driver.execute_script("arguments[0].scrollIntoView(true);", chk)
        time.sleep(1)
        driver.execute_script("arguments[0].click();", chk)
        time.sleep(2) # Esperar que el JS copie los datos
    except Exception as e:
        bus.emit("info", message=f"❌ Error al dar clic en el Checkbox: {e}")

    # 7. LLENAR FECHA DE NACIMIENTO (Después del checkbox para que no se borre)
    bus.emit("info", message="Ingresando fecha de nacimiento...")
    try:
        set_val_js("tc_fecha_nacimiento", "01-01-1990") 
    except Exception as e:
        bus.emit("info", message=f"❌ Error ingresando fecha de nacimiento: {e}")

    # Scroll final para ver el botón de pagar
    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
    time.sleep(2)
    return True


# ==========================================
# --- FLUJO VUELOS ---
# ==========================================
STEPS = [
    "Iniciar sesión",
    "Abrir módulo de reservas",
    "Buscar vuelos (aéreo)",
    "Confirmar tarifa",
    "Datos del pasajero",
    "Módulo de pago",
    "Pago procesado"  # <-- Nuevo paso
]

def build_driver():
    opts = webdriver.ChromeOptions()
    logging_prefs = {"performance": "ALL"}
    if config.ENABLE_BROWSER_CONSOLE:
        logging_prefs["browser"] = "ALL"
    opts.set_capability("goog:loggingPrefs", logging_prefs)
    if config.HEADLESS:
        opts.add_argument("--headless=new")
    else:
        opts.add_argument("--start-maximized")

    if os.getenv("NETA_DOCKER") == "1":
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--window-size=1920,1080")

    d = webdriver.Chrome(options=opts)
    d.execute_cdp_cmd("Network.enable", {})
    return d

def loc(key):
    kind, val = config.SEL[key]
    if kind is None:
        raise RuntimeError(f"Selector '{key}' no configurado")
    return BY[kind], val


def _fechas_reserva(hoy=None):
    """Elige el inicio entre las 30 fechas a partir de tres meses calendario."""
    hoy = hoy if hoy is not None else date.today()
    incremento_anio, indice_mes = divmod(hoy.month - 1 + 3, 12)
    anio = hoy.year + incremento_anio
    mes = indice_mes + 1
    dia = min(hoy.day, monthrange(anio, mes)[1])
    fecha_minima = date(anio, mes, dia)
    inicio = fecha_minima + timedelta(days=random.randrange(30))
    return inicio, inicio + timedelta(days=1)


def login_netactica(driver, esperar_elemento, click_seguro):
    driver.get(config.BASE_URL)
    esperar_elemento("login_user").send_keys(config.USERNAME)
    esperar_elemento("login_pass").send_keys(config.PASSWORD)
    esperar_elemento("login_service").send_keys(config.SERVICE)
    click_seguro("login_submit")
    WebDriverWait(driver, config.TIEMPO_ESPERA).until(
        lambda d: "Login.aspx" not in d.current_url
    )
    time.sleep(2)


def _finish_network_execution(caso, net, succeeded, itinerary, inicio, fin, error, execution_uuid):
    if net:
        time.sleep(1)
        net.stop()
        if net.ident is not None:
            net.join(timeout=5)
        if not net.is_alive():
            try:
                net.collect_browser_console()
            except Exception:
                bus.emit("info", message="No se pudo recuperar la consola del navegador.")
    persist_runner_execution(caso, succeeded, itinerary, inicio, fin, error, net, execution_uuid)
    return net is None or not net.is_alive()


def run_flow(single_execution_uuid=None):
    execution_uuid = single_execution_uuid or uuid4()
    inicio = utc_now()
    failure = None
    bus.emit("reset", steps=STEPS)
    driver, net, rec = None, None, None
    current = None
    confirmed_itinerary = None
    flow_succeeded = False

    def step(i, fn):
        nonlocal current
        current = i
        bus.emit("step", index=i, name=STEPS[i], status="running")
        fn()
        # AQUI SE TOMA LA SCREENSHOT
        shot = None
        try:
            png = driver.get_screenshot_as_png()
            if png:
                shot = base64.b64encode(png).decode()
        except Exception as e:
            bus.emit("info", message=f"No se pudo tomar captura en el paso {i}: {e}")
        bus.emit("step", index=i, name=STEPS[i], status="ok", screenshot=shot)

    try:
        driver = build_driver()
        net = NetworkCollector(driver, capture_browser=config.ENABLE_BROWSER_CONSOLE)
        net.start()

        time.sleep(1.5) 
        try:
            rect = driver.get_window_rect()
            chrome_bbox = {
                "left": rect["x"], "top": rect["y"], 
                "width": rect["width"], "height": rect["height"]
            }
        except Exception:
            chrome_bbox = None

        rec = ScreenRecorder(filename=f"aereo_{int(time.time())}", fps=6, bbox=chrome_bbox)
        rec.start()
        bus.emit("recording_started")
        
        def esperar_elemento(key, tiempo=None):
            t = tiempo if tiempo else config.TIEMPO_ESPERA
            return WebDriverWait(driver, t).until(EC.presence_of_element_located(loc(key)))

        def click_seguro(key):
            el = esperar_elemento(key)
            try:
                WebDriverWait(driver, 10).until(EC.element_to_be_clickable(loc(key))).click()
            except (ElementClickInterceptedException, ElementNotInteractableException, TimeoutException):
                driver.execute_script("arguments[0].scrollIntoView(true);", el)
                time.sleep(1)
                driver.execute_script("arguments[0].click();", el)
            time.sleep(1)

        def entrar_frame_seguro(frame_id):
            WebDriverWait(driver, config.TIEMPO_ESPERA).until(EC.frame_to_be_available_and_switch_to_it((By.ID, frame_id)))

        def volver_al_inicio():
            driver.switch_to.default_content()

        def reconectar_iframe():
            volver_al_inicio()
            entrar_frame_seguro(config.FRAME_TAB_1)
            entrar_frame_seguro(config.FRAME_FLOW)
            time.sleep(1)

        def login():
            login_netactica(driver, esperar_elemento, click_seguro)

        def reservas():
            volver_al_inicio()
            click_seguro("crear_reserva")
            try:
                modal_btn = WebDriverWait(driver, 10).until(EC.element_to_be_clickable(loc("seguir_sin_cliente")))
                driver.execute_script("arguments[0].click();", modal_btn)
                time.sleep(5) 
            except TimeoutException:
                pass
            volver_al_inicio()
            entrar_frame_seguro(config.FRAME_TAB_0)
            entrar_frame_seguro(config.FRAME_FLOW)
            
            try:
                WebDriverWait(driver, 5).until(EC.visibility_of_element_located(loc("login_user")))
                esperar_elemento("login_user").send_keys(config.USERNAME)
                esperar_elemento("login_pass").send_keys(config.PASSWORD)
                esperar_elemento("login_service").send_keys(config.SERVICE)
                click_seguro("login_submit")
                time.sleep(4)
                volver_al_inicio()
                entrar_frame_seguro(config.FRAME_TAB_0)
                entrar_frame_seguro(config.FRAME_FLOW)
            except TimeoutException:
                pass

            click_seguro("tab_aereos")
            time.sleep(3) 
            
            box = esperar_elemento("sucursal_single", 15)
            if "PracticanteAutoma" not in box.text:
                driver.execute_script("arguments[0].scrollIntoView(true);", box)
                time.sleep(1)
                driver.execute_script("arguments[0].click();", box)
                time.sleep(1.5) 
                search_input = esperar_elemento("sucursal_search", 10)
                search_input.send_keys("PracticanteAutoma")
                time.sleep(1.5) 
                search_input.send_keys(Keys.TAB)
                time.sleep(1.5)

            org_input = esperar_elemento("origen")
            org_input.clear()
            org_input.send_keys(config.ORIGEN)
            time.sleep(2) 
            try:
                driver.find_element(By.CSS_SELECTOR, "ul.ui-autocomplete li:first-child").click()
            except:
                org_input.send_keys(Keys.ARROW_DOWN)
                org_input.send_keys(Keys.ENTER)
            time.sleep(1)
            
            dst_input = esperar_elemento("destino")
            dst_input.clear()
            dst_input.send_keys(config.DESTINO)
            time.sleep(2)
            try:
                driver.find_element(By.CSS_SELECTOR, "ul.ui-autocomplete li:first-child").click()
            except:
                dst_input.send_keys(Keys.ARROW_DOWN)
                dst_input.send_keys(Keys.ENTER)
            time.sleep(1)
            
            ida, vuelta = _fechas_reserva()
            start_date = esperar_elemento("fecha_ida")
            driver.execute_script("arguments[0].value = arguments[1];", start_date, ida.strftime("%d-%m-%Y"))
            end_date = esperar_elemento("fecha_vuelta")
            driver.execute_script("arguments[0].value = arguments[1];", end_date, vuelta.strftime("%d-%m-%Y"))
            bus.emit("info", message=f"Fechas de vuelo: {ida:%d-%m-%Y} a {vuelta:%d-%m-%Y}.")
            time.sleep(1)
            
            try:
                Select(driver.find_element(*loc("adultos"))).select_by_value(config.ADULTOS)
            except Exception: 
                pass

        def buscar():
            click_seguro("buscar_aereo")
            time.sleep(10) 
            reconectar_iframe()
            esperar_elemento("resultado_ida", 60)

        def confirmar():
            el_ida = esperar_elemento("resultado_ida")
            driver.execute_script("arguments[0].scrollIntoView(true);", el_ida)
            time.sleep(1)
            driver.execute_script("arguments[0].click();", el_ida)
            time.sleep(2)
            try: 
                el_vuelta = esperar_elemento("resultado_vuelta", 5)
                driver.execute_script("arguments[0].click();", el_vuelta)
                time.sleep(2)
            except Exception: 
                pass
            click_seguro("seleccionar_vuelos")
            time.sleep(4) 

            reconectar_iframe()
            time.sleep(3)
            esperar_elemento("btn_tarifa_basica", 30)

        def datos():
            click_seguro("btn_tarifa_basica")
            time.sleep(2)
            click_seguro("btn_seguir")
            time.sleep(3)
            
            reconectar_iframe()
            time.sleep(3)
            Select(esperar_elemento("pax_titulo")).select_by_value("0") 
            esperar_elemento("pax_nombre").send_keys(config.PAX_NOMBRE)
            esperar_elemento("pax_apellido").send_keys(config.PAX_APELLIDO)
            esperar_elemento("pax_documento").send_keys(config.PAX_DOC)
            
            nac = esperar_elemento("pax_nacionalidad")
            nac.clear()
            nac.send_keys(config.PAX_NACIONALIDAD)
            time.sleep(2)
            try:
                opt_nac = WebDriverWait(driver, 10).until(EC.element_to_be_clickable((By.CSS_SELECTOR, "ul.ui-autocomplete li:first-child")))
                driver.execute_script("arguments[0].click();", opt_nac)
            except TimeoutException:
                nac.send_keys(Keys.ARROW_DOWN)
                nac.send_keys(Keys.TAB)
            time.sleep(1.5) 
            
            try:
                Select(esperar_elemento("pax_dob_dia", 5)).select_by_value("1")
                time.sleep(0.5)
                Select(esperar_elemento("pax_dob_mes", 5)).select_by_value("1")
                time.sleep(0.5)
                Select(esperar_elemento("pax_dob_anio", 5)).select_by_value("1990")
            except Exception:
                pass

            esperar_elemento("pax_email").send_keys(config.PAX_EMAIL)
            esperar_elemento("pax_telefono").send_keys(config.PAX_TELEFONO)

        def pago():
            click_seguro("chk_terminos")
            click_seguro("btn_continuar_datos")
            time.sleep(5)
            
            reconectar_iframe()
            esperar_elemento("btn_pagar", 30)
            
            llenar_pago_tarjeta(driver, esperar_elemento, click_seguro, config, config.FRAME_FLOW)

        # --- NUEVO PASO: PAGO PROCESADO ---
        def pago_procesado():
            nonlocal confirmed_itinerary
            reconectar_iframe()
            bus.emit("info", message="Haciendo clic en Pagar...")
            
            btn_pagar = WebDriverWait(driver, 20).until(EC.presence_of_element_located(loc("tc_btn_pagar")))
            driver.execute_script("arguments[0].scrollIntoView(true);", btn_pagar)
            time.sleep(1)
            driver.execute_script("arguments[0].click();", btn_pagar)
            
            bus.emit("info", message="Procesando el pago, esperando confirmación de la página...")
            time.sleep(20) # Esperar a que cargue la pasarela / confirmación
            
            # Esperar a que el documento esté completamente cargado
            try:
                WebDriverWait(driver, 30).until(
                    lambda d: d.execute_script("return document.readyState") == "complete"
                )
                time.sleep(3) # Pequeña pausa para que renderice los elementos
            except Exception as e:
                bus.emit("info", message=f"Aviso esperando carga: {e}")
            confirmed_itinerary = _get_confirmed_itinerary(driver)

        for i, fn in enumerate([login, reservas, buscar, confirmar, datos, pago, pago_procesado]):
            step(i, fn)
        
        bus.emit("info", message="¡Flujo completado con éxito!")
        flow_succeeded = True
        bus.emit("done", ok=True)

    except Exception as e:
        idx = current if current is not None else 0
        bus.emit("step", index=idx, name=STEPS[idx], status="error", error=str(e))
        failure = traceback.format_exc()
        bus.emit("done", ok=False, error=failure)
    finally:
        fin = utc_now()
        try:
            if rec:
                rec.stop()
                video_url = rec.get_video_url()
                bus.emit("recording_stopped", video_url=video_url)
        except Exception:
            bus.emit("info", message="No se pudo finalizar la grabación local.")
        network_stopped = _finish_network_execution(
            "Aéreos", net, flow_succeeded, confirmed_itinerary, inicio, fin, failure, execution_uuid
        )
        if driver:
            retained = False
            retain_session_result = "no ejecutado"
            if (flow_succeeded and confirmed_itinerary is not None and network_stopped
                    and cancellation_state.REUSAR_SESION):
                retain_session_result = cancellation_state.retain_session(driver, confirmed_itinerary)
                retained = retain_session_result
                if retained:
                    bus.emit("pago_completado", itinerario=confirmed_itinerary)
            failure_reasons = []
            if not flow_succeeded:
                failure_reasons.append("flow_succeeded=False")
            if confirmed_itinerary is None:
                failure_reasons.append("confirmed_itinerary=None")
            if not network_stopped:
                failure_reasons.append("network_stopped=False")
            if not cancellation_state.REUSAR_SESION:
                failure_reasons.append("REUSAR_SESION=False")
            if not retained and retain_session_result != "no ejecutado":
                failure_reasons.append(f"retain_session devolvió {retain_session_result!r}")
            bus.emit("info", message=(
                f"Diagnóstico retención Aéreo: flow_succeeded={flow_succeeded}, "
                f"confirmed_itinerary={confirmed_itinerary!r}, network_stopped={network_stopped}, "
                f"retain_session={retain_session_result!r}, retained={retained}; "
                f"{'condición fallida: ' + ', '.join(failure_reasons) if failure_reasons else 'sin condiciones fallidas'}"
            ))
            if not retained:
                driver.quit()


# ==========================================
# --- FLUJO HOTELES ---
# ==========================================
HOTEL_STEPS = [
    "Iniciar sesión",
    "Abrir módulo de reservas",
    "Buscar hoteles",
    "Datos del pasajero (Hotel)",
    "Módulo de pago (Hotel)",
    "Pago procesado"  # <-- Nuevo paso
]

def run_hotel(single_execution_uuid=None):
    execution_uuid = single_execution_uuid or uuid4()
    inicio = utc_now()
    failure = None
    bus.emit("reset", steps=HOTEL_STEPS)
    driver, net, rec = None, None, None
    current = None
    confirmed_itinerary = None
    flow_succeeded = False

    def step(i, fn):
        nonlocal current
        current = i
        bus.emit("step", index=i, name=HOTEL_STEPS[i], status="running")
        fn()
        # AQUI SE TOMA LA SCREENSHOT
        shot = None
        try:
            png = driver.get_screenshot_as_png()
            if png:
                shot = base64.b64encode(png).decode()
        except Exception as e:
            bus.emit("info", message=f"No se pudo tomar captura en el paso {i}: {e}")
        bus.emit("step", index=i, name=HOTEL_STEPS[i], status="ok", screenshot=shot)

    try:
        driver = build_driver()
        net = NetworkCollector(driver, capture_browser=config.ENABLE_BROWSER_CONSOLE)
        net.start()

        time.sleep(1.5)
        try:
            rect = driver.get_window_rect()
            chrome_bbox = {
                "left": rect["x"], "top": rect["y"], 
                "width": rect["width"], "height": rect["height"]
            }
        except Exception:
            chrome_bbox = None

        rec = ScreenRecorder(filename=f"hotel_{int(time.time())}", fps=6, bbox=chrome_bbox)
        rec.start()
        bus.emit("recording_started")
        
        def esperar_elemento(key, tiempo=None):
            t = tiempo if tiempo else config.TIEMPO_ESPERA
            return WebDriverWait(driver, t).until(EC.presence_of_element_located(loc(key)))

        def click_seguro(key):
            el = esperar_elemento(key)
            try:
                WebDriverWait(driver, 10).until(EC.element_to_be_clickable(loc(key))).click()
            except (ElementClickInterceptedException, ElementNotInteractableException, TimeoutException):
                driver.execute_script("arguments[0].scrollIntoView(true);", el)
                time.sleep(1)
                driver.execute_script("arguments[0].click();", el)
            time.sleep(1)

        def entrar_frame_seguro(frame_id):
            WebDriverWait(driver, config.TIEMPO_ESPERA).until(EC.frame_to_be_available_and_switch_to_it((By.ID, frame_id)))

        def volver_al_inicio():
            driver.switch_to.default_content()

        def reconectar_iframe():
            volver_al_inicio()
            entrar_frame_seguro(config.FRAME_TAB_1)
            entrar_frame_seguro(config.FRAME_FLOW)
            time.sleep(1)

        def login():
            login_netactica(driver, esperar_elemento, click_seguro)

        def reservas():
            volver_al_inicio()
            click_seguro("crear_reserva")
            try:
                modal_btn = WebDriverWait(driver, 10).until(EC.element_to_be_clickable(loc("seguir_sin_cliente")))
                driver.execute_script("arguments[0].click();", modal_btn)
                time.sleep(5) 
            except TimeoutException:
                pass
            
            volver_al_inicio()
            entrar_frame_seguro(config.FRAME_TAB_0)
            entrar_frame_seguro(config.FRAME_FLOW)
            
            try:
                WebDriverWait(driver, 5).until(EC.visibility_of_element_located(loc("login_user")))
                esperar_elemento("login_user").send_keys(config.USERNAME)
                esperar_elemento("login_pass").send_keys(config.PASSWORD)
                esperar_elemento("login_service").send_keys(config.SERVICE)
                click_seguro("login_submit")
                time.sleep(4)
                volver_al_inicio()
                entrar_frame_seguro(config.FRAME_TAB_0)
                entrar_frame_seguro(config.FRAME_FLOW)
            except TimeoutException:
                pass

            click_seguro("tab_hotel")
            time.sleep(3) 
            
            box = esperar_elemento("sucursal_single", 15)
            if "PracticanteAutoma" not in box.text:
                driver.execute_script("arguments[0].scrollIntoView(true);", box)
                time.sleep(1)
                driver.execute_script("arguments[0].click();", box)
                time.sleep(1.5) 
                search_input = esperar_elemento("sucursal_search", 10)
                search_input.send_keys("PracticanteAutoma")
                time.sleep(1.5) 
                search_input.send_keys(Keys.TAB)
                time.sleep(1.5)

            dest = esperar_elemento("hotel_destino")
            dest.clear()
            dest.send_keys(config.HOTEL_DESTINO) 
            time.sleep(2)
            try:
                driver.find_element(By.CSS_SELECTOR, "ul.ui-autocomplete li:first-child").click()
            except:
                dest.send_keys(Keys.ARROW_DOWN)
                dest.send_keys(Keys.ENTER)
            time.sleep(1)

            entrada, salida = _fechas_reserva()
            checkin = esperar_elemento("hotel_checkin")
            driver.execute_script("arguments[0].value = arguments[1];", checkin, entrada.strftime("%d-%m-%Y"))
            checkout = esperar_elemento("hotel_checkout")
            driver.execute_script("arguments[0].value = arguments[1];", checkout, salida.strftime("%d-%m-%Y"))
            driver.execute_script("arguments[0].blur();", checkout)
            bus.emit("info", message=f"Fechas de hotel: {entrada:%d-%m-%Y} a {salida:%d-%m-%Y}.")
            time.sleep(2)

            try:
                Select(esperar_elemento("hotel_habitaciones")).select_by_value(config.HOTEL_HABITACIONES)
                Select(esperar_elemento("hotel_adultos")).select_by_value(config.HOTEL_ADULTOS)
                Select(esperar_elemento("hotel_ninos")).select_by_value(config.HOTEL_NINOS)
            except Exception as e:
                pass

        def buscar_hotel():
            click_seguro("buscar_hotel")
            time.sleep(10) 
            reconectar_iframe()
            esperar_elemento("hotel_categoria_2_estrellas", 60)

        def datos_hotel():
            reconectar_iframe()
            time.sleep(2)
            try:
                cat = esperar_elemento("hotel_categoria_2_estrellas", 10)
                if not cat.is_selected():
                    driver.execute_script("arguments[0].click();", cat)
                    time.sleep(2)
            except Exception:
                pass

            btn_sel = esperar_elemento("hotel_seleccionar", 20)
            driver.execute_script("arguments[0].scrollIntoView(true);", btn_sel)
            time.sleep(1)
            driver.execute_script("arguments[0].click();", btn_sel)
            time.sleep(5) 
            
            reconectar_iframe()
            time.sleep(3)
            esperar_elemento("pax_titulo", 30)

            bus.emit("info", message="Ingresando datos del pasajero...")
            Select(esperar_elemento("pax_titulo")).select_by_value("0") 
            esperar_elemento("pax_nombre").send_keys(config.PAX_NOMBRE)
            esperar_elemento("pax_apellido").send_keys(config.PAX_APELLIDO)
            esperar_elemento("pax_documento").send_keys(config.PAX_DOC)
            
            nac = esperar_elemento("pax_nacionalidad")
            nac.clear()
            nac.send_keys(config.PAX_NACIONALIDAD)
            time.sleep(2)
            try:
                opt_nac = WebDriverWait(driver, 10).until(EC.element_to_be_clickable((By.CSS_SELECTOR, "ul.ui-autocomplete li:first-child")))
                driver.execute_script("arguments[0].click();", opt_nac)
            except TimeoutException:
                nac.send_keys(Keys.ARROW_DOWN)
                nac.send_keys(Keys.TAB)
            time.sleep(1.5) 
            
            try:
                Select(esperar_elemento("pax_dob_dia", 5)).select_by_value("1")
                time.sleep(0.5)
                Select(esperar_elemento("pax_dob_mes", 5)).select_by_value("1")
                time.sleep(0.5)
                Select(esperar_elemento("pax_dob_anio", 5)).select_by_value("1990")
            except Exception:
                pass

            esperar_elemento("pax_email").send_keys(config.PAX_EMAIL)
            esperar_elemento("pax_telefono").send_keys(config.PAX_TELEFONO)

        def pago_hotel():
            click_seguro("chk_terminos")
            click_seguro("btn_continuar_datos")
            time.sleep(5)
            
            reconectar_iframe()
            esperar_elemento("btn_pagar", 30)
            
            llenar_pago_tarjeta(driver, esperar_elemento, click_seguro, config, config.FRAME_FLOW)

        # --- NUEVO PASO: PAGO PROCESADO (Hotel) ---
        def pago_procesado():
            nonlocal confirmed_itinerary
            reconectar_iframe()
            bus.emit("info", message="Haciendo clic en Pagar...")
            
            btn_pagar = WebDriverWait(driver, 20).until(EC.presence_of_element_located(loc("tc_btn_pagar")))
            driver.execute_script("arguments[0].scrollIntoView(true);", btn_pagar)
            time.sleep(1)
            driver.execute_script("arguments[0].click();", btn_pagar)
            
            bus.emit("info", message="Procesando el pago, esperando confirmación de la página...")
            time.sleep(20) 
            
            try:
                WebDriverWait(driver, 30).until(
                    lambda d: d.execute_script("return document.readyState") == "complete"
                )
                time.sleep(3) 
            except Exception as e:
                bus.emit("info", message=f"Aviso esperando carga: {e}")
            confirmed_itinerary = _get_confirmed_itinerary(driver)

        for i, fn in enumerate([login, reservas, buscar_hotel, datos_hotel, pago_hotel, pago_procesado]):
            step(i, fn)

        try:
            os.makedirs("debug", exist_ok=True)
            with open("debug/pago_debug.html", "w", encoding="utf-8") as f:
                f.write(driver.page_source)
            driver.save_screenshot("debug/pago_debug.png")
        except Exception as e:
            bus.emit("info", message=f"No se pudo guardar la depuración del pago: {e}")
        
        bus.emit("info", message="¡Flujo completado con éxito!")
        flow_succeeded = True
        bus.emit("done", ok=True)

    except Exception as e:
        idx = current if current is not None else 0
        bus.emit("step", index=idx, name=HOTEL_STEPS[idx], status="error", error=str(e))
        failure = traceback.format_exc()
        bus.emit("done", ok=False, error=failure)
    finally:
        fin = utc_now()
        try:
            if rec:
                rec.stop()
                video_url = rec.get_video_url()
                bus.emit("recording_stopped", video_url=video_url)
        except Exception:
            bus.emit("info", message="No se pudo finalizar la grabación local.")
        network_stopped = _finish_network_execution(
            "Hoteles", net, flow_succeeded, confirmed_itinerary, inicio, fin, failure, execution_uuid
        )
        if driver:
            retained = False
            retain_session_result = "no ejecutado"
            if (flow_succeeded and confirmed_itinerary is not None and network_stopped
                    and cancellation_state.REUSAR_SESION):
                retain_session_result = cancellation_state.retain_session(driver, confirmed_itinerary)
                retained = retain_session_result
                if retained:
                    bus.emit("pago_completado", itinerario=confirmed_itinerary)
            failure_reasons = []
            if not flow_succeeded:
                failure_reasons.append("flow_succeeded=False")
            if confirmed_itinerary is None:
                failure_reasons.append("confirmed_itinerary=None")
            if not network_stopped:
                failure_reasons.append("network_stopped=False")
            if not cancellation_state.REUSAR_SESION:
                failure_reasons.append("REUSAR_SESION=False")
            if not retained and retain_session_result != "no ejecutado":
                failure_reasons.append(f"retain_session devolvió {retain_session_result!r}")
            bus.emit("info", message=(
                f"Diagnóstico retención Hotel: flow_succeeded={flow_succeeded}, "
                f"confirmed_itinerary={confirmed_itinerary!r}, network_stopped={network_stopped}, "
                f"retain_session={retain_session_result!r}, retained={retained}; "
                f"{'condición fallida: ' + ', '.join(failure_reasons) if failure_reasons else 'sin condiciones fallidas'}"
            ))
            if not retained:
                driver.quit()
