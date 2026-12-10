"""Estado compartido para reutilizar la sesión entre reserva y cancelación."""
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any


REUSAR_SESION = True
SESSION_TIMEOUT_SECONDS = 30 * 60

logger = logging.getLogger(__name__)
_lock = threading.RLock()
_session = None
_expiry_timer = None


@dataclass(frozen=True)
class RetainedSession:
    driver: Any
    itinerary: str
    flow_thread: threading.Thread
    expires_at: float


def retain_session(driver, itinerary, flow_thread=None):
    """Conserva el navegador tras un flujo pagado y confirmado."""
    global _session, _expiry_timer

    if not REUSAR_SESION or not itinerary:
        return False

    session = RetainedSession(
        driver=driver,
        itinerary=str(itinerary),
        flow_thread=flow_thread or threading.current_thread(),
        expires_at=time.monotonic() + SESSION_TIMEOUT_SECONDS,
    )
    with _lock:
        previous = _session
        if _expiry_timer:
            _expiry_timer.cancel()
        _session = session
        _expiry_timer = threading.Timer(
            SESSION_TIMEOUT_SECONDS, _expire_session
        )
        _expiry_timer.daemon = True
        _expiry_timer.start()

    if previous and previous.driver is not driver:
        previous.driver.quit()
    return True


def get_retained_session():
    """Devuelve la sesión vigente sin transferir su propiedad."""
    with _lock:
        session = _session
    if session and time.monotonic() >= session.expires_at:
        close_retained_session()
        return None
    return session


def take_retained_session():
    """Transfiere la sesión al flujo de cancelación y desactiva su timeout."""
    global _session, _expiry_timer

    with _lock:
        session = _session
        _session = None
        if _expiry_timer:
            _expiry_timer.cancel()
            _expiry_timer = None

    if session and time.monotonic() >= session.expires_at:
        session.driver.quit()
        return None
    return session


def close_retained_session():
    """Descarta y cierra el navegador retenido, si existe."""
    session = take_retained_session()
    if session:
        session.driver.quit()


def _expire_session():
    try:
        close_retained_session()
    except Exception:
        logger.exception("No se pudo cerrar el navegador al expirar la sesión")
