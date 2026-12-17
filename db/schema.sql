CREATE TABLE IF NOT EXISTS case_executions (
    id BIGSERIAL PRIMARY KEY,
    single_execution_uuid UUID UNIQUE NOT NULL,
    caso TEXT NOT NULL,
    resultado VARCHAR(20) NOT NULL CHECK (resultado IN ('PASSED', 'FAILED')),
    itinerario TEXT,
    inicio_utc TIMESTAMPTZ,
    fin_utc TIMESTAMPTZ,
    network_capture JSONB,
    network_summary JSONB,
    error_detail TEXT,
    captured_at_utc TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS case_executions_result_idx ON case_executions (resultado);
CREATE INDEX IF NOT EXISTS case_executions_capture_date_idx
    ON case_executions (captured_at_utc DESC, id DESC);

COMMENT ON COLUMN case_executions.id IS 'Identificador interno de la fila.';
COMMENT ON COLUMN case_executions.single_execution_uuid IS 'Identificador estable de la ejecución para consultas y reintentos.';
COMMENT ON COLUMN case_executions.caso IS 'Nombre del caso ejecutado.';
COMMENT ON COLUMN case_executions.resultado IS 'Resultado final del caso.';
COMMENT ON COLUMN case_executions.itinerario IS 'Referencia de itinerario confirmada, si está disponible.';
COMMENT ON COLUMN case_executions.inicio_utc IS 'Inicio de la ejecución.';
COMMENT ON COLUMN case_executions.fin_utc IS 'Fin de la ejecución.';
COMMENT ON COLUMN case_executions.network_capture IS 'Detalle técnico filtrado y redactado.';
COMMENT ON COLUMN case_executions.network_summary IS 'Indicadores calculados a partir de la captura filtrada.';
COMMENT ON COLUMN case_executions.error_detail IS 'Descripción redactada del fallo.';
COMMENT ON COLUMN case_executions.captured_at_utc IS 'Fecha de inserción inicial.';
