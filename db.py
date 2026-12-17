"""Acceso a las ejecuciones mediante conexiones PostgreSQL de corta duración."""
from contextlib import closing
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import Json, RealDictCursor

load_dotenv(Path(__file__).with_name(".env"))
logger = logging.getLogger(__name__)

LIST_FIELDS = """
    id, single_execution_uuid::text AS single_execution_uuid, caso, resultado,
    itinerario, inicio_utc, fin_utc, captured_at_utc, network_summary
"""


class DatabaseUnavailable(RuntimeError):
    pass


def get_connection():
    url = os.getenv("DATABASE_URL")
    if url:
        return psycopg2.connect(url, connect_timeout=4)
    if os.getenv("POSTGRES_HOST"):
        return psycopg2.connect(
            host=os.environ["POSTGRES_HOST"], user=os.getenv("POSTGRES_USER", "netactica"),
            password=os.getenv("POSTGRES_PASSWORD"), dbname=os.getenv("POSTGRES_DB", "netactica_logs"),
            connect_timeout=4,
        )
    raise DatabaseUnavailable("Configura DATABASE_URL para acceder al historial.")


def _execute(query, parameters=None, *, fetch=None):
    try:
        with closing(get_connection()) as connection:
            with connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("SET LOCAL statement_timeout = '10s'")
                cursor.execute(query, parameters)
                if fetch == "one":
                    return cursor.fetchone()
                if fetch == "all":
                    return cursor.fetchall()
    except psycopg2.Error as exc:
        logger.warning("PostgreSQL: %s (SQLSTATE=%s)", type(exc).__name__, exc.pgcode)
        raise DatabaseUnavailable("PostgreSQL no está disponible o el esquema requiere revisión.") from None


def init_db():
    schema = Path(__file__).with_name("db") / "schema.sql"
    _execute(schema.read_text(encoding="utf-8"))


def save_case_execution(*, single_execution_uuid, caso, resultado, itinerario, inicio_utc,
                        fin_utc, network_capture, network_summary, error_detail):
    return _execute(
        """
        INSERT INTO case_executions (
            single_execution_uuid, caso, resultado, itinerario, inicio_utc, fin_utc,
            network_capture, network_summary, error_detail
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (single_execution_uuid) DO UPDATE SET
            caso = EXCLUDED.caso, resultado = EXCLUDED.resultado, itinerario = EXCLUDED.itinerario,
            inicio_utc = EXCLUDED.inicio_utc, fin_utc = EXCLUDED.fin_utc,
            network_capture = EXCLUDED.network_capture, network_summary = EXCLUDED.network_summary,
            error_detail = EXCLUDED.error_detail
        RETURNING id, single_execution_uuid::text AS single_execution_uuid
        """,
        (str(single_execution_uuid), caso, resultado, itinerario, inicio_utc, fin_utc,
         Json(network_capture), Json(network_summary), error_detail),
        fetch="one",
    )


def list_case_executions(limit=50, offset=0):
    rows = _execute(
        f"""SELECT {LIST_FIELDS} FROM case_executions
            ORDER BY captured_at_utc DESC, id DESC LIMIT %s OFFSET %s""",
        (limit, offset), fetch="all",
    )
    return [_restore_execution_timing(row) for row in rows]


def get_case_execution(execution_uuid):
    row = _execute(
        f"""SELECT {LIST_FIELDS}, error_detail, network_capture FROM case_executions
            WHERE single_execution_uuid = %s""",
        (str(execution_uuid),), fetch="one",
    )
    return _restore_execution_timing(row) if row is not None else None


def get_network_capture(execution_uuid):
    row = _execute(
        """SELECT network_capture, network_summary, inicio_utc, fin_utc FROM case_executions
           WHERE single_execution_uuid = %s""",
        (str(execution_uuid),), fetch="one",
    )
    if row is None:
        return None
    _restore_execution_timing(row)
    return {"network_capture": row["network_capture"], "network_summary": row["network_summary"]}


def _restore_execution_timing(row):
    """Usa las columnas TIMESTAMPTZ para corregir la lectura de capturas anteriores."""
    start, finish = row["inicio_utc"], row["fin_utc"]
    for key in ("network_capture", "network_summary"):
        value = row.get(key)
        if not isinstance(value, dict):
            continue
        if start is not None:
            value["started_at"] = start.isoformat()
        if finish is not None:
            value["finished_at"] = finish.isoformat()
        if start is not None and finish is not None and value.get("duration_ms") is None:
            value["duration_ms"] = round((finish - start).total_seconds() * 1000, 3)
    return row
