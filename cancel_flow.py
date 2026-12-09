# cancel_flow.py
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from runner import build_driver  # el mismo que ya usan, para respetar NETA_DOCKER


def cancelar_reserva(itinerario: str, usuario: str, clave: str, url_login: str, log=print):
    """Abre un navegador NUEVO, entra con las credenciales, busca el
    itinerario en Reservas y lo cancela. Devuelve True si quedó cancelado."""
    driver = build_driver()          # navegador independiente del de la reserva
    wait = WebDriverWait(driver, 30)
    try:
        # 1) Login
        log("Cancelación: abriendo nuevo navegador y haciendo login")
        driver.get(url_login)
        wait.until(EC.presence_of_element_located((By.ID, "USUARIO_ID"))).send_keys(usuario)   # AJUSTAR
        driver.find_element(By.ID, "CLAVE_ID").send_keys(clave)                                 # AJUSTAR
        driver.find_element(By.XPATH, "//button[@type='submit']").click()                       # AJUSTAR

        # 2) Ir a Reservas
        log("Cancelación: entrando a Reservas")
        wait.until(EC.element_to_be_clickable((By.XPATH, "//a[contains(.,'Reservas')]"))).click()  # AJUSTAR

        # 3) Buscar el itinerario
        log(f"Cancelación: buscando itinerario {itinerario}")
        campo = wait.until(EC.presence_of_element_located((By.ID, "BUSCADOR_ITINERARIO_ID")))   # AJUSTAR
        campo.clear()
        campo.send_keys(itinerario)
        driver.find_element(By.XPATH, "//button[contains(.,'Buscar')]").click()                 # AJUSTAR

        # 4) Abrir la reserva encontrada y cancelar
        fila = wait.until(EC.element_to_be_clickable(
            (By.XPATH, f"//*[contains(text(),'{itinerario}')]")))
        fila.click()
        wait.until(EC.element_to_be_clickable(
            (By.XPATH, "//button[contains(.,'Cancelar')]"))).click()                            # AJUSTAR

        # 5) Confirmar el popup/modal
        wait.until(EC.element_to_be_clickable(
            (By.XPATH, "//button[contains(.,'Confirmar') or contains(.,'Sí') or contains(.,'Aceptar')]"))).click()

        # 6) Verificar estado
        wait.until(EC.presence_of_element_located(
            (By.XPATH, "//*[contains(translate(.,'CANELDO','canELDO'),'cancelad')]")))
        log("Cancelación: reserva cancelada ✅")
        return True
    except Exception as e:
        log(f"Cancelación: error -> {e}")
        return False
    finally:
        driver.quit()