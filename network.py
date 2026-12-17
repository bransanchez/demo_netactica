"""Captura el tráfico de red de Chrome (como la pestaña Network de DevTools)
usando los logs de rendimiento de Selenium (CDP)."""
import json, logging, re, threading, time, uuid
from events import MAX_CONSOLE_EVENTS, bus

MAX_BODY = 20000
_BROWSER_POLL_INTERVAL = 1.0
_MAX_BROWSER_LOG_ERRORS = 3
_logger = logging.getLogger(__name__)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|passphrase|secret|token|access[_-]?token|"
    r"refresh[_-]?token|authorization|cookie|api[_-]?key)\b"
    r"(\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_SENSITIVE_QUERY = re.compile(
    r"(?i)([?&](?:password|passwd|secret|token|access[_-]?token|"
    r"refresh[_-]?token|authorization|cookie|api[_-]?key)=)[^&#\s\"']*"
)
_BEARER_TOKEN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_COOKIE_HEADER = re.compile(r"(?im)\b(?:cookie|set-cookie)\s*:\s*[^\r\n]*")
_URL_CREDENTIALS = re.compile(r"(?i)(https?://)[^/@\s]+@")


def _sanitize_console_text(value):
    text = str(value)
    text = _URL_CREDENTIALS.sub(r"\1[REDACTED]@", text)
    text = _SENSITIVE_QUERY.sub(r"\1[REDACTED]", text)
    text = _COOKIE_HEADER.sub("Cookie: [REDACTED]", text)
    text = _BEARER_TOKEN.sub("Bearer [REDACTED]", text)
    return _SENSITIVE_ASSIGNMENT.sub(r"\1\2[REDACTED]", text)


def _response_details(request, response):
    request.update(
        status=response["status"],
        mime=response.get("mimeType"),
        remote_ip=response.get("remoteIPAddress"),
        remote_port=response.get("remotePort"),
        res_headers=response.get("headers", {}),
    )


def _finish_timing(request, end, timing, downloaded):
    start = request["t0"]
    total = max(0, round((end - start) * 1000, 3))
    request["time_ms"] = total
    if not timing or "requestTime" not in timing:
        return

    baseline = round((timing["requestTime"] - start) * 1000, 3)

    def offset(field):
        value = timing.get(field, -1)
        return round(baseline + value, 3) if value >= 0 else None

    ssl_start, ssl_end = offset("sslStart"), offset("sslEnd")
    connect_start, connect_end = offset("connectStart"), offset("connectEnd")
    has_ssl = (
        None not in (connect_start, ssl_start, ssl_end, connect_end)
        and connect_start <= ssl_start < ssl_end <= connect_end
    )
    # CDP includes the TLS handshake within the initial connection interval.
    connection = [("connect", connect_start, connect_end)]
    if has_ssl:
        connection = [
            ("connect", connect_start, ssl_start),
            ("tls", ssl_start, ssl_end),
            ("connect", ssl_end, connect_end),
        ]
    headers_start = offset("receiveHeadersStart")
    headers_end = offset("receiveHeadersEnd")
    send_end = offset("sendEnd")
    waiting = (
        ("wait", send_end, headers_start) if headers_start is not None
        else ("response", send_end, headers_end)
    )
    intervals = [
        ("queued", 0, baseline),
        ("proxy", offset("proxyStart"), offset("proxyEnd")),
        ("dns", offset("dnsStart"), offset("dnsEnd")),
        *connection,
        ("send", offset("sendStart"), send_end),
        waiting,
        ("headers", headers_start, headers_end),
        ("download", headers_end, total if downloaded else None),
    ]

    segments = []
    cursor = 0
    for phase, phase_start, phase_end in intervals:
        if phase_start is None or phase_end is None:
            continue
        phase_start = min(total, max(cursor, phase_start))
        phase_end = min(total, phase_end)
        if phase_end <= phase_start:
            continue
        if phase_start > cursor:
            segments.append({"phase": "unmeasured", "ms": phase_start - cursor})
        segments.append({"phase": phase, "ms": phase_end - phase_start})
        cursor = phase_end

    if segments:
        if total > cursor:
            segments.append({"phase": "unmeasured", "ms": total - cursor})
        request["timing_segments"] = segments


class NetworkCollector(threading.Thread):
    def __init__(self, driver, event_bus=bus, capture_browser=False):
        super().__init__(daemon=True)
        self.driver = driver
        self.event_bus = event_bus
        self.capture_browser = capture_browser
        self.session_id = uuid.uuid4().hex if capture_browser else None
        self.browser_log_errors = 0
        self.console_records = 0
        self._console_limit_reported = False
        self.reqs = {}
        self.timings = {}
        self.stop_flag = threading.Event()
        self.capture_lock = threading.Lock()
        self.captured_requests = {}
        self.console = []
        self.navigations = []
        self.websockets = []

    def run(self):
        last_error = None
        next_browser_poll = time.monotonic()
        while not self.stop_flag.is_set():
            try:
                for entry in self.driver.get_log("performance"):
                    self._handle(json.loads(entry["message"])["message"])
                if last_error:
                    self.event_bus.emit("info", message="Captura de red restablecida.")
                    last_error = None
            except Exception as exc:
                error = str(exc)
                if error != last_error:
                    self.event_bus.emit("info", message=f"Error capturando tráfico de red: {error}")
                    last_error = error

            if self.capture_browser and time.monotonic() >= next_browser_poll:
                try:
                    entries = self.driver.get_log("browser")
                    self.browser_log_errors = 0
                    for entry in entries:
                        if self.console_records >= MAX_CONSOLE_EVENTS:
                            if not self._console_limit_reported:
                                _logger.warning(
                                    "Se alcanzó el límite de registros de consola de la ejecución %s",
                                    self.session_id,
                                )
                                self._console_limit_reported = True
                            continue
                        self.event_bus.emit(
                            "console",
                            session_id=self.session_id,
                            timestamp=entry.get("timestamp"),
                            level=entry.get("level", "INFO"),
                            message=_sanitize_console_text(entry.get("message", "")),
                            source=_sanitize_console_text(entry.get("source", "")),
                        )
                        self.console_records += 1
                except Exception as exc:
                    self.browser_log_errors += 1
                    _logger.warning(
                        "Error capturando Browser Console Logs (%s/%s): %s",
                        self.browser_log_errors,
                        _MAX_BROWSER_LOG_ERRORS,
                        _sanitize_console_text(exc),
                    )
                    if self.browser_log_errors >= _MAX_BROWSER_LOG_ERRORS:
                        self.capture_browser = False
                        _logger.error(
                            "Se deshabilitó la captura de consola para la ejecución %s",
                            self.session_id,
                        )
                finally:
                    next_browser_poll = time.monotonic() + _BROWSER_POLL_INTERVAL

            time.sleep(0.25)

    def stop(self):
        self.stop_flag.set()

    def collect_browser_console(self):
        entries = self.driver.get_log("browser")
        with self.capture_lock:
            self.console.extend(entries)

    def snapshot(self):
        with self.capture_lock:
            return {
                "requests": list(self.captured_requests.values()),
                "console": list(self.console),
                "navigations": list(self.navigations),
                "websockets": list(self.websockets),
            }

    def _emit_request(self, request):
        with self.capture_lock:
            self.captured_requests[request["id"]] = dict(request)
        self.event_bus.emit("net", **request)

    def _handle(self, msg):
        m, p = msg.get("method"), msg.get("params", {})
        rid = p.get("requestId")
        if m == "Page.frameNavigated":
            frame = p["frame"]
            with self.capture_lock:
                self.navigations.append({
                    "url": frame["url"], "frame_id": frame["id"], "parent_id": frame.get("parentId"),
                })
        elif m == "Network.webSocketCreated":
            with self.capture_lock:
                self.websockets.append({"url": p["url"]})
        elif m == "Network.requestWillBeSent":
            timestamp = p["timestamp"]
            redirect = p.get("redirectResponse")
            previous = self.reqs.get(rid)
            self.timings.pop(rid, None)
            if redirect and previous:
                _response_details(previous, redirect)
                previous.update(state="done", size=redirect.get("encodedDataLength"))
                _finish_timing(previous, timestamp, redirect.get("timing"), downloaded=False)
                self._emit_request(previous)

            r = p["request"]
            self.reqs[rid] = {
                "id": f"{rid}:{timestamp}" if previous else rid,
                "url": r["url"], "method": r["method"],
                "type": p.get("type", ""), "req_headers": r.get("headers", {}),
                "post_data": r.get("postData"), "t0": timestamp,
                "status": None, "state": "pending",
            }
            self._emit_request(self.reqs[rid])
        elif m == "Network.responseReceived" and rid in self.reqs:
            r = p["response"]
            q = self.reqs[rid]
            _response_details(q, r)
            q["type"] = p.get("type") or q["type"]
            self.timings[rid] = r.get("timing")
            self._emit_request(q)
        elif m == "Network.loadingFinished" and rid in self.reqs:
            q = self.reqs[rid]
            q["state"] = "done"
            _finish_timing(q, p["timestamp"], self.timings.pop(rid, None), downloaded=True)
            q["size"] = p.get("encodedDataLength")
            if q["type"] in ("XHR", "Fetch", "Document"):
                try:
                    b = self.driver.execute_cdp_cmd("Network.getResponseBody", {"requestId": rid})
                    body = b.get("body", "")
                    q.update(body=body[:MAX_BODY], body_base64=b.get("base64Encoded", False),
                             body_truncated=len(body) > MAX_BODY)
                except Exception:
                    pass
            self._emit_request(q)
        elif m == "Network.loadingFailed" and rid in self.reqs:
            q = self.reqs[rid]
            q.update(state="failed", error=p.get("errorText"))
            _finish_timing(q, p["timestamp"], self.timings.pop(rid, None), downloaded=False)
            self._emit_request(q)
