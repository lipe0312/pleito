BEGIN;

SET search_path TO pleito, public;

REVOKE ALL PRIVILEGES ON rejeicao_vaga
    FROM PUBLIC, pleito_app, pleito_painel, pleito_leitura, pleito_chat, pleito_agente;
REVOKE ALL PRIVILEGES ON SEQUENCE rejeicao_vaga_id_seq
    FROM PUBLIC, pleito_app, pleito_painel, pleito_leitura, pleito_chat, pleito_agente;
GRANT SELECT ON rejeicao_vaga TO pleito_app, pleito_painel, pleito_leitura;
GRANT INSERT (vaga_id, versao_id, motivo) ON rejeicao_vaga TO pleito_painel;
GRANT USAGE ON SEQUENCE rejeicao_vaga_id_seq TO pleito_painel;

ALTER TABLE rejeicao_vaga ENABLE ROW LEVEL SECURITY;
CREATE POLICY rejeicao_leitura ON rejeicao_vaga FOR SELECT
    TO pleito_app, pleito_painel, pleito_leitura USING (true);
CREATE POLICY rejeicao_cria ON rejeicao_vaga FOR INSERT
    TO pleito_painel WITH CHECK (true);

REVOKE EXECUTE ON FUNCTION registrar_aplicacao_manual() FROM PUBLIC;

REVOKE ALL PRIVILEGES ON aplicacao_manual
    FROM PUBLIC, pleito_app, pleito_painel, pleito_leitura;
GRANT SELECT ON aplicacao_manual TO pleito_painel, pleito_leitura;
GRANT INSERT (pendencia_id, aprovacao_id) ON aplicacao_manual TO pleito_painel;

ALTER TABLE aplicacao_manual ENABLE ROW LEVEL SECURITY;
CREATE POLICY aplicacao_leitura ON aplicacao_manual FOR SELECT
    TO pleito_painel, pleito_leitura USING (true);
CREATE POLICY aplicacao_cria ON aplicacao_manual FOR INSERT
    TO pleito_painel WITH CHECK (true);

GRANT INSERT (vaga_id, categoria, detalhe, link) ON pendencia TO pleito_painel;

ALTER TABLE pendencia ENABLE ROW LEVEL SECURITY;
CREATE POLICY pendencia_leitura ON pendencia FOR SELECT
    TO pleito_app, pleito_painel, pleito_leitura USING (true);
CREATE POLICY pendencia_cria_app ON pendencia FOR INSERT
    TO pleito_app WITH CHECK (true);
CREATE POLICY pendencia_cria_painel ON pendencia FOR INSERT
    TO pleito_painel WITH CHECK (categoria = 'gupy_manual' AND resolvida_em IS NULL);
CREATE POLICY pendencia_resolve ON pendencia FOR UPDATE
    TO pleito_app, pleito_painel
    USING (resolvida_em IS NULL) WITH CHECK (resolvida_em IS NOT NULL);

GRANT EXECUTE ON FUNCTION abrir_pendencia_do_agente(bigint, nome_agente) TO pleito_agente;

CREATE FUNCTION exigir_painel_no_pedido_de_refacao() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    IF NOT pg_has_role(current_user, 'pleito_painel', 'MEMBER') THEN
        RAISE EXCEPTION 'pedido de refacao recusado: so o painel registra'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$;

REVOKE EXECUTE ON FUNCTION exigir_painel_no_pedido_de_refacao() FROM PUBLIC;

CREATE TRIGGER auditoria_pedido_de_refacao_so_do_painel
    BEFORE INSERT ON auditoria
    FOR EACH ROW WHEN (NEW.acao = 'pedir_refacao')
    EXECUTE FUNCTION exigir_painel_no_pedido_de_refacao();

COMMIT;
