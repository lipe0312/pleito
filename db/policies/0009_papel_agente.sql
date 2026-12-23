BEGIN;

SET search_path TO pleito, public;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pleito_agente') THEN
        CREATE ROLE pleito_agente NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pleito_agente_login') THEN
        CREATE ROLE pleito_agente_login NOLOGIN IN ROLE pleito_agente;
    END IF;
END
$$;

ALTER ROLE pleito_agente_login SET search_path TO pleito, public;

GRANT USAGE ON SCHEMA pleito TO pleito_agente;

REVOKE ALL PRIVILEGES ON rodada_agente, entrega_agente, pedido_decisao
    FROM PUBLIC, pleito_app, pleito_painel, pleito_leitura, pleito_chat;
REVOKE ALL PRIVILEGES ON SEQUENCE
    rodada_agente_id_seq,
    entrega_agente_id_seq,
    pedido_decisao_id_seq
    FROM PUBLIC, pleito_app, pleito_painel, pleito_leitura, pleito_chat;

GRANT SELECT ON historico_versao_curriculo TO pleito_app, pleito_painel, pleito_leitura;
GRANT SELECT ON entrega_agente TO pleito_app, pleito_painel, pleito_leitura;
GRANT SELECT ON rodada_agente, pedido_decisao TO pleito_painel, pleito_leitura;
GRANT UPDATE (confirmado_em) ON pedido_decisao TO pleito_painel;
GRANT INSERT (agente) ON versao_curriculo TO pleito_app, pleito_chat;

GRANT SELECT ON vaga, versao_curriculo, rodada_agente, entrega_agente TO pleito_agente;
GRANT SELECT (chave, ligada) ON flag_sistema TO pleito_agente;
GRANT SELECT (id, nome) ON empresa TO pleito_agente;
GRANT SELECT (id, slug, nome) ON fonte TO pleito_agente;
GRANT INSERT (
    vaga_id,
    familia,
    idioma,
    numero,
    caminho_tex,
    caminho_pdf,
    hash_pdf,
    paginas,
    linhas_livres,
    validacao,
    prompt_versao,
    modelo,
    origem,
    agente
) ON versao_curriculo TO pleito_agente;
GRANT INSERT (agente) ON rodada_agente TO pleito_agente;
GRANT INSERT (rodada_id, vaga_id, versao_id, agente) ON entrega_agente TO pleito_agente;
GRANT INSERT (rodada_id, vaga_id, versao_id, agente, pedido, motivo)
    ON pedido_decisao TO pleito_agente;
GRANT USAGE ON SEQUENCE
    versao_curriculo_id_seq,
    rodada_agente_id_seq,
    entrega_agente_id_seq,
    pedido_decisao_id_seq
    TO pleito_agente;

ALTER TABLE rodada_agente ENABLE ROW LEVEL SECURITY;
ALTER TABLE entrega_agente ENABLE ROW LEVEL SECURITY;
ALTER TABLE pedido_decisao ENABLE ROW LEVEL SECURITY;

CREATE POLICY vaga_leitura_agente ON vaga FOR SELECT TO pleito_agente USING (true);
CREATE POLICY versao_leitura_agente ON versao_curriculo FOR SELECT TO pleito_agente USING (true);
CREATE POLICY versao_escrita_agente ON versao_curriculo FOR INSERT TO pleito_agente
    WITH CHECK (paginas = 1 AND origem = 'agente');
CREATE POLICY flag_leitura_agente ON flag_sistema FOR SELECT TO pleito_agente
    USING (chave = 'sistema_ativo');

CREATE POLICY rodada_leitura ON rodada_agente FOR SELECT
    TO pleito_agente, pleito_painel, pleito_leitura USING (true);
CREATE POLICY rodada_abre ON rodada_agente FOR INSERT TO pleito_agente WITH CHECK (true);

CREATE POLICY entrega_leitura ON entrega_agente FOR SELECT
    TO pleito_agente, pleito_app, pleito_painel, pleito_leitura USING (true);
CREATE POLICY entrega_registra ON entrega_agente FOR INSERT TO pleito_agente
    WITH CHECK (decisao IS NULL);

CREATE POLICY pedido_leitura ON pedido_decisao FOR SELECT
    TO pleito_painel, pleito_leitura USING (true);
CREATE POLICY pedido_registra ON pedido_decisao FOR INSERT TO pleito_agente
    WITH CHECK (confirmado_em IS NULL);
CREATE POLICY pedido_confirma ON pedido_decisao FOR UPDATE TO pleito_painel
    USING (confirmado_em IS NULL)
    WITH CHECK (confirmado_em IS NOT NULL);

COMMIT;
