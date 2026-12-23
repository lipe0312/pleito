BEGIN;

SET search_path TO pleito, public;

CREATE VIEW motivo_da_nota WITH (security_barrier = true) AS
SELECT
    v.id AS vaga_id,
    CASE
        WHEN jsonb_typeof(p.resultado -> 'justificativa') = 'string'
        THEN p.resultado ->> 'justificativa'
    END AS motivo,
    ARRAY(
        SELECT alerta #>> '{}'
        FROM jsonb_array_elements(
            CASE
                WHEN jsonb_typeof(p.resultado -> 'alertas') = 'array' THEN p.resultado -> 'alertas'
                ELSE '[]'::jsonb
            END
        ) AS elemento(alerta)
        WHERE jsonb_typeof(alerta) = 'string'
    ) AS alertas
FROM vaga v
CROSS JOIN LATERAL (
    SELECT a.depois -> 'resultado' AS resultado
    FROM auditoria a
    WHERE a.entidade = 'vaga'
      AND a.entidade_id = v.id::text
      AND a.acao = 'pontuacao_final'
      AND a.ator = 'triagem'
    ORDER BY a.id DESC
    LIMIT 1
) p;

COMMIT;
