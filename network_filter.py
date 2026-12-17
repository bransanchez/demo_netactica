"""Reduce y redacta capturas CDP y exportaciones de Amatista."""
from collections import Counter
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
import json
import math
import re
import unicodedata
from urllib.parse import parse_qsl, unquote, unquote_plus, urlencode, urlsplit, urlunsplit

MASK = "[REDACTADO]"
SENSITIVE = (
    r"(?:[a-z_-]*(?:token|password|passwd|cookie|secret|authorization|session|credential|"
    r"email|correo|phone|telefono|celular|passport|pasaporte|documento|cardnumber|"
    r"numerotarjeta|securitycode|codigoseguridad|lastfour|last4|apikey)[a-z_-]*|"
    r"(?:card|cc)[_ -]?number|numero[_-]?tarjeta|n[uú]mero\s+de\s+tarjeta|credit[_-]?card|"
    r"security[_-]?code|(?:card[_-]?)?last[_ -]?(?:4|four)(?:[_-]?digits)?|[uú]ltimos\s*4|"
    r"document(?:[_-]?(?:number|id))?|identification(?:number)?|id[_-]?number|"
    r"cedula|c[eé]dula|contrase[nñ]a|pin|pan|cvv2?|cvc2?|cid|tarjeta|card|"
    r"password|pwd|api[_-]?key|auth|access[_-]?key|signature|username|usuario|"
    r"passenger[_-]?name|first[_-]?name|last[_-]?name|full[_-]?name|nombre|apellido)"
)
SENSITIVE_KEY = re.compile(SENSITIVE, re.I)
ASSIGNMENT = re.compile(
    rf"""(?P<key>\b{SENSITIVE}["']?\s*[:=]\s*)"""
    r"""(?:"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?|[^&,\n<}\]]+)""",
    re.I,
)
EMAIL = re.compile(r"[\w.+%'-]+@[\w.-]+\.[a-z]{2,}", re.I)
NUMBER = re.compile(r"(?<![\w.])\+?\d(?:[\s().-]?\d){6,18}(?![\w.])")
LABELED_NUMBER = re.compile(rf"(\b{SENSITIVE}\b[ \t]+)(?:\+?\d[\d .()-]*|[A-Z]{{1,3}}\d+)", re.I)
JWT = re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+\b")
BASE64 = re.compile(r"(?i)data:[^\s,\"']{0,100};base64,[A-Z0-9+/=_-]+|(?<![\w/-])[A-Za-z0-9+/_-]{100,}={0,2}")
TEXT_URL = re.compile(r'''(?:https?|wss?)://[^\s<>"']+''', re.I)
STATIC_EXTENSIONS = re.compile(
    r"\.(?:m?js|css|map|png|jpe?g|gif|svg|webp|avif|ico|woff2?|ttf|otf|mp[34]|webm|html?|hbs)$",
    re.I,
)
NOISE = re.compile(r"keep[-_]?alive|analytics|googletagmanager|doubleclick|(?:^|/)(?:assets|static|templates?|plantillas)(?:/|$)", re.I)
KINDS = {"document": "Document", "xhr": "XHR", "fetch": "Fetch"}
SAFE_HEADERS = frozenset({
    "accept", "accept-language", "cache-control", "content-encoding", "content-length",
    "content-type", "date", "location", "origin", "referer", "retry-after", "server-timing",
})
REQUEST_FIELDS = (
    "url", "method", "status", "state", "time_ms", "timing_ms", "timing_segments", "error",
    "mime", "size", "from_cache", "t0", "started_at_ms", "start_ms",
)
CAPTURE_FIELDS = (
    "case_code", "case_name", "execution_mode", "passed",
)
CAPTURE_TIMESTAMPS = ("captured_at", "started_at", "finished_at")


def _capture_timestamp(value):
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if timestamp.utcoffset() is not None:
            return timestamp.isoformat()
    return None


def _capture_itinerary(value):
    if not isinstance(value, str) or not value:
        return None
    # Solo el campo dedicado admite IDs numéricos. Los números en texto
    # libre, cuerpos, consola y URLs siguen sujetos al filtro de PII.
    if re.fullmatch(r"[0-9]{5,12}", value):
        return value
    return redactar_pii(value)


def _redact_text(value):
    value = TEXT_URL.sub(lambda match: _redact_url(match[0]), value)
    return _redact_plain_text(value)


def _redact_plain_text(value):
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", "", value)
    value = EMAIL.sub(MASK, value)
    value = re.sub(r"\b(?:Bearer|Basic)\s+[\w./+=-]+", MASK, value, flags=re.I)
    value = JWT.sub(MASK, value)
    value = BASE64.sub(MASK, value)
    value = ASSIGNMENT.sub(lambda match: match["key"] + MASK, value)
    value = LABELED_NUMBER.sub(lambda match: match[1] + MASK, value)
    return NUMBER.sub(MASK, value)


def _redact_url(value):
    try:
        url = urlsplit(value)
    except ValueError:
        return MASK
    path = []
    hide_next = False
    for segment in url.path.split("/"):
        decoded = unquote(segment)
        path.append(MASK if hide_next else _redact_plain_text(decoded).replace("?", "%3F").replace("#", "%23"))
        hide_next = bool(SENSITIVE_KEY.fullmatch(decoded))
    query = urlencode([
        (_redact_plain_text(key), MASK) for key, _ in parse_qsl(url.query, keep_blank_values=True)
    ])
    netloc = _redact_plain_text(url.netloc.rsplit("@", 1)[-1])
    return urlunsplit((url.scheme, netloc, "/".join(path), query, ""))


def redactar_pii(data):
    """Redacta claves sensibles y las formas comunes de PII en texto y URLs."""
    if isinstance(data, dict):
        return {
            _redact_plain_text(key): (
                MASK if SENSITIVE_KEY.fullmatch(key)
                else _redact_url(value) if isinstance(value, str) and key.lower() in {"url", "href", "location", "referer", "origin"}
                else redactar_pii(value)
            )
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [redactar_pii(value) for value in data]
    if isinstance(data, str):
        decoded = unescape(data)
        if "%" in decoded:
            decoded = unquote(decoded)
        return _redact_text(decoded)
    if isinstance(data, float) and not math.isfinite(data):
        return None
    if type(data) is int and 7 <= len(str(abs(data))) <= 19:
        return MASK
    return data


def _host(url):
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _is_netactica(url):
    host = _host(url)
    return host == "netactica.com" or host.endswith(".netactica.com")


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _safe_fields(entry, fields):
    item = {
        key: value for key in fields if key in entry
        and (value := entry[key]) is not None and type(value) in (str, int, float, bool)
    }
    return {
        key: value if type(value) is int else redactar_pii({key: value})[key]
        for key, value in item.items()
    }


def _failed(request):
    status = request.get("status")
    return (
        isinstance(request.get("state"), str)
        and request["state"].lower() in {"failed", "error", "canceled", "cancelled"}
    ) or bool(request.get("error")) or (
        str(status).isdigit() and 400 <= int(status) <= 599
    )


class _PageText(HTMLParser):
    hidden_tags = {"script", "style", "head", "template", "textarea", "noscript", "svg"}

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden_tags:
            self.hidden.append(tag)

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


def _page_text(value):
    if not isinstance(value, str):
        return ""
    parser = _PageText()
    parser.feed(value)
    parser.close()
    return redactar_pii(" ".join(" ".join(parser.text).split()))[:3000]


def _body(value):
    flags = ("b64", "base64Encoded", "body_base64")
    if isinstance(value, dict):
        if any(value.get(key) for key in flags):
            return None
        if "body" in value and value.keys() <= {"body", *flags, "body_truncated"}:
            value = value["body"]
    if value is None:
        return None
    if isinstance(value, str):
        if value.startswith("data:") or re.search(r"<(?:!doctype|html|script|form|input|body)\b", value, re.I):
            return None
        if re.search(r"[\x00-\x08\x0e-\x1f\ufffd]", value):
            return None
        try:
            value = json.loads(value)
        except ValueError:
            if re.match(r"^[\w.%+-]+=", value) and "&" in value:
                value = dict(parse_qsl(value, keep_blank_values=True))
            else:
                return redactar_pii(unquote_plus(value) if "%" in value else value)[:10000]
    return json.dumps(redactar_pii(value), ensure_ascii=False, allow_nan=False)[:10000]


def _headers(headers):
    if not isinstance(headers, dict):
        return {}
    return {
        key: redactar_pii({key.lower(): value})[key.lower()][:1000]
        for key, value in headers.items()
        if key.lower() in SAFE_HEADERS and isinstance(value, str)
    }


def _entries(data, key):
    values = data.get(key)
    return [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []


def filtrar_network_json(data):
    """Conserva diagnóstico de Netactica y metadatos de fallos de terceros."""
    filtered = redactar_pii({key: data[key] for key in CAPTURE_FIELDS if key in data})
    for key in CAPTURE_TIMESTAMPS:
        if key in data:
            filtered[key] = _capture_timestamp(data[key])
    if "itinerario" in data:
        filtered["itinerario"] = _capture_itinerary(data["itinerario"])
    if "duration_ms" in data:
        duration = _number(data["duration_ms"])
        filtered["duration_ms"] = duration if duration is not None and duration >= 0 else None
    bodies = data.get("bodies")
    bodies = bodies if isinstance(bodies, dict) else {}
    filtered["requests"] = []
    for request in _entries(data, "requests"):
        url = request.get("url")
        kind = KINDS.get(str(request.get("type", "")).lower())
        if not isinstance(url, str) or not _host(url) or not kind:
            continue
        path = unquote(urlsplit(url).path)
        if NOISE.search(_host(url) + path) or (
            STATIC_EXTENSIONS.search(path) and not (kind == "Document" and path.lower().endswith((".html", ".htm")))
        ):
            continue
        internal = _is_netactica(url)
        if not internal and not _failed(request):
            continue
        item = _safe_fields(request, REQUEST_FIELDS)
        for key in ("timing_ms", "timing_segments"):
            timing = request.get(key)
            if isinstance(timing, dict):
                item[key] = {
                    _redact_plain_text(phase): value for phase, value in timing.items()
                    if _number(value) is not None
                }
            elif isinstance(timing, list):
                item[key] = [_safe_fields(phase, ("phase", "ms")) for phase in timing if isinstance(phase, dict)]
        item["type"] = kind
        if internal:
            item["req_headers"] = _headers(request.get("req_headers"))
            item["res_headers"] = _headers(request.get("res_headers"))
            request_id = request.get("id", request.get("request_id"))
            response = request.get("response_body", request.get("body"))
            if response is None and isinstance(request_id, (str, int)):
                response = bodies.get(str(request_id))
            if request.get("b64") or request.get("body_base64") or request.get("base64Encoded"):
                response = None
            if kind == "Document":
                page = request.get("page_text")
                if not page and isinstance(response, str) and "html" in str(request.get("mime", "")).lower():
                    page = response
                if text := _page_text(page):
                    item["page_text"] = text
            else:
                request_body = _body(request.get("request_body", request.get("post_data")))
                if request_body is not None:
                    item["request_body"] = request_body
                mime = str(request.get("mime") or "").lower()
                if not mime.startswith(("image/", "audio/", "video/", "font/", "application/octet-stream", "application/pdf")):
                    if (response_body := _body(response)) is not None:
                        item["response_body"] = response_body
        filtered["requests"].append(item)
    for key, fields in {
        "console": ("level", "message", "text", "source", "timestamp", "url"),
        "navigations": ("url", "timestamp", "frame_id", "frameId", "parent_id", "type"),
        "websockets": ("url", "timestamp", "type"),
        "frames": ("frame_id", "frameId", "parent_id", "url"),
    }.items():
        filtered[key] = []
        for entry in _entries(data, key):
            item = _safe_fields(entry, fields)
            for field in ("message", "text"):
                if isinstance(item.get(field), str):
                    item[field] = item[field][:2000]
            filtered[key].append(item)
    return filtered


def _duration_ms(data):
    duration = _number(data.get("duration_ms"))
    if duration is not None:
        return duration
    try:
        start = datetime.fromisoformat(data["started_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(data["finished_at"].replace("Z", "+00:00"))
        return max(0, round((end - start).total_seconds() * 1000, 3))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def generar_network_summary(filtered_data):
    requests = filtered_data.get("requests", [])
    failed = [item for item in requests if _failed(item)]
    hosts = {_host(item["url"]) for item in requests if item.get("url")}
    timed = sorted(
        (item for item in requests if _number(item.get("time_ms")) is not None),
        key=lambda item: item["time_ms"], reverse=True,
    )
    docs = [item["time_ms"] for item in timed if item["type"] == "Document"]
    xhrs = [item["time_ms"] for item in timed if item["type"] in {"XHR", "Fetch"}]
    clock = [item["t0"] for item in requests if _number(item.get("t0")) is not None]
    baseline = min(clock, default=None)
    error_times = []
    for item in failed:
        start = _number(item.get("started_at_ms", item.get("start_ms")))
        if start is None and baseline is not None and _number(item.get("t0")) is not None:
            start = (item["t0"] - baseline) * 1000
        if start is not None:
            error_times.append(round(start + (_number(item.get("time_ms")) or 0), 3))
    console = Counter(
        (str(item.get("level", "")).upper(), str(item.get("message", item.get("text", "")))[:240])
        for item in filtered_data.get("console", [])
    )
    pages = [item["page_text"] for item in requests if item.get("page_text")]
    page_text = "\n".join(pages)
    search = unicodedata.normalize("NFKD", page_text.lower()).encode("ascii", "ignore").decode()
    markers = {key: bool(re.search(rf"\b{key}(?:s|es)?\b", search))
               for key in ("reserva", "pago", "confirmacion", "error")}
    itinerary = re.search(r"\bitinerario\s*[:#-]\s*([A-Z0-9-]{4,24})\b", page_text, re.I)
    navigations = filtered_data.get("navigations", [])
    return {
        "total_requests": len(requests),
        "duration_ms": _duration_ms(filtered_data),
        "started_at": filtered_data.get("started_at"),
        "finished_at": filtered_data.get("finished_at"),
        "hosts_count": len(hosts - {""}),
        "passed": filtered_data.get("passed"),
        "errors_total": len(failed),
        "errors_netactica": sum(_is_netactica(item["url"]) for item in failed),
        "errors_external": sum(not _is_netactica(item["url"]) for item in failed),
        "console_errors": sum(count for (level, _), count in console.items() if level in {"ERROR", "SEVERE"}),
        "console_warnings": sum(count for (level, _), count in console.items() if level in {"WARN", "WARNING"}),
        "first_error_at_ms": min(error_times, default=None),
        "failed_urls": [
            {"url": item.get("url"), "status": item.get("status"),
             "reason": str(item.get("error") or (
                 f"HTTP {item['status']}" if str(item.get("status", "")).isdigit()
                 else item.get("state") or "Error de red"
             ))[:240]}
            for item in failed
        ],
        "slowest": [
            {key: item.get(key) for key in ("url", "method", "type", "status", "time_ms")}
            for item in timed[:5]
        ],
        "slowest_document_ms": max(docs, default=None),
        "slowest_xhr_ms": max(xhrs, default=None),
        "avg_document_ms": round(sum(docs) / len(docs), 3) if docs else None,
        "p95_ms": timed[len(timed) - math.ceil(len(timed) * .95)]["time_ms"] if timed else None,
        "pages_with_text": len(pages),
        "page_markers": markers,
        "has_error_page": markers["error"],
        "has_confirmation_page": markers["confirmacion"],
        "detected_itinerary": filtered_data.get("itinerario") or (itinerary[1] if itinerary else None),
        "top_console_messages": [
            {"level": level, "message": message, "count": count}
            for (level, message), count in console.most_common(5)
        ],
        "navigations_count": len(navigations),
        "frames_used": bool(filtered_data.get("frames") or any(item.get("parent_id") for item in navigations)),
        "websockets_used": bool(filtered_data.get("websockets")),
    }
