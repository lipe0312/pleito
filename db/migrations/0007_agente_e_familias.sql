BEGIN;

SET search_path TO pleito, public;

DROP VIEW historico_versao_curriculo;

ALTER TYPE familia RENAME TO familia_antiga;

CREATE TYPE familia AS ENUM (
    'backend_arquitetura',
    'dados_ml_ia',
    'fullstack_frontend',
    'iot_embarcados_visao'
);

ALTER TABLE versao_curriculo
    ALTER COLUMN familia TYPE familia USING (
        CASE familia::text
            WHEN 'backend' THEN 'backend_arquitetura'
            WHEN 'dados' THEN 'dados_ml_ia'
            WHEN 'fullstack' THEN 'fullstack_frontend'
            WHEN 'ia' THEN 'dados_ml_ia'
        END
    )::familia;

ALTER TABLE resposta_banco
    ALTER COLUMN familia TYPE familia USING (
        CASE familia::text
            WHEN 'backend' THEN 'backend_arquitetura'
            WHEN 'dados' THEN 'dados_ml_ia'
            WHEN 'fullstack' THEN 'fullstack_frontend'
            WHEN 'ia' THEN 'dados_ml_ia'
        END
    )::familia;

DROP TYPE familia_antiga;

CREATE DOMAIN nome_agente AS text CHECK (VALUE ~ '^[a-z][a-z0-9_-]{1,39}$');

CREATE TYPE tipo_pedido AS ENUM ('aprovar', 'rejeitar', 'ajustar', 'adiar');

ALTER TABLE versao_curriculo
    ADD COLUMN agente nome_agente,
    ADD CONSTRAINT versao_agente_identificado CHECK ((origem = 'agente') = (agente IS NOT NULL)),
    ADD CONSTRAINT versao_com_vaga UNIQUE (id, vaga_id);

CREATE TABLE rodada_agente (
    id        bigserial PRIMARY KEY,
    agente    nome_agente NOT NULL,
    aberta_em timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT rodada_com_agente UNIQUE (id, agente)
);

CREATE TABLE entrega_agente (
    id          bigserial PRIMARY KEY,
    rodada_id   bigint NOT NULL,
    vaga_id     bigint NOT NULL,
    versao_id   bigint NOT NULL,
    agente      nome_agente NOT NULL,
    entregue_em timestamptz NOT NULL DEFAULT now(),
    decisao     tipo_pedido,
    CONSTRAINT entrega_unica UNIQUE (vaga_id, versao_id),
    CONSTRAINT entrega_na_rodada UNIQUE (rodada_id, vaga_id, versao_id, agente),
    CONSTRAINT entrega_da_rodada_do_agente
        FOREIGN KEY (rodada_id, agente) REFERENCES rodada_agente (id, agente),
    CONSTRAINT entrega_de_versao_da_vaga
        FOREIGN KEY (versao_id, vaga_id) REFERENCES versao_curriculo (id, vaga_id) ON DELETE CASCADE
);

CREATE TABLE pedido_decisao (
    id            bigserial PRIMARY KEY,
    rodada_id     bigint NOT NULL,
    vaga_id       bigint NOT NULL,
    versao_id     bigint NOT NULL,
    agente        nome_agente NOT NULL,
    pedido        tipo_pedido NOT NULL,
    motivo        text,
    pedido_em     timestamptz NOT NULL DEFAULT now(),
    confirmado_em timestamptz,
    CONSTRAINT pedido_de_vaga_entregue_na_rodada
        FOREIGN KEY (rodada_id, vaga_id, versao_id, agente)
        REFERENCES entrega_agente (rodada_id, vaga_id, versao_id, agente) ON DELETE CASCADE
);

CREATE INDEX pedido_da_entrega_idx ON pedido_decisao (rodada_id, vaga_id, versao_id);

CREATE FUNCTION exigir_vaga_aberta_para_o_agente() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    PERFORM 1 FROM vaga WHERE id = NEW.vaga_id FOR NO KEY UPDATE;
    IF NOT EXISTS (
        SELECT 1
        FROM vaga
        WHERE id = NEW.vaga_id
          AND estado IN ('triada', 'pontuada', 'variante_gerada', 'aguardando_aprovacao')
    ) THEN
        RAISE EXCEPTION 'versao do agente recusada: a vaga nao esta aberta para proposta'
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM aprovacao a
        JOIN versao_curriculo vc ON vc.id = a.versao_id
        WHERE a.vaga_id = NEW.vaga_id
          AND a.invalidada_em IS NULL
          AND (a.consumida_em IS NOT NULL OR a.expira_em > now())
          AND vc.numero = (SELECT MAX(numero) FROM versao_curriculo WHERE vaga_id = NEW.vaga_id)
    ) THEN
        RAISE EXCEPTION 'versao do agente recusada: a vaga ja tem aprovacao valida'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER versao_curriculo_agente_vaga_aberta
    BEFORE INSERT ON versao_curriculo
    FOR EACH ROW
    WHEN (NEW.origem = 'agente')
    EXECUTE FUNCTION exigir_vaga_aberta_para_o_agente();

CREATE FUNCTION auditar_escrita_do_agente() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    INSERT INTO auditoria (ator, acao, entidade, entidade_id, depois)
    VALUES (
        'agente:' || NEW.agente, TG_ARGV[0], TG_TABLE_NAME, NEW.id::text,
        to_jsonb(NEW) - 'validacao'
    );
    RETURN NEW;
END
$$;

CREATE TRIGGER versao_curriculo_auditoria_do_agente
    AFTER INSERT ON versao_curriculo
    FOR EACH ROW
    WHEN (NEW.origem = 'agente')
    EXECUTE FUNCTION auditar_escrita_do_agente('criar_versao');

CREATE TRIGGER rodada_agente_auditoria
    AFTER INSERT ON rodada_agente
    FOR EACH ROW EXECUTE FUNCTION auditar_escrita_do_agente('abrir_rodada');

CREATE TRIGGER entrega_agente_auditoria
    AFTER INSERT ON entrega_agente
    FOR EACH ROW EXECUTE FUNCTION auditar_escrita_do_agente('entregar_versao');

CREATE TRIGGER pedido_decisao_auditoria
    AFTER INSERT ON pedido_decisao
    FOR EACH ROW EXECUTE FUNCTION auditar_escrita_do_agente('pedir_decisao');

CREATE FUNCTION registrar_confirmacao_do_pedido() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    UPDATE entrega_agente
    SET decisao = NEW.pedido
    WHERE vaga_id = NEW.vaga_id AND versao_id = NEW.versao_id;
    INSERT INTO auditoria (ator, acao, entidade, entidade_id, antes, depois)
    VALUES (
        'painel', 'confirmar_pedido', TG_TABLE_NAME, NEW.id::text, to_jsonb(OLD), to_jsonb(NEW)
    );
    RETURN NEW;
END
$$;

CREATE TRIGGER pedido_decisao_confirmado
    AFTER UPDATE ON pedido_decisao
    FOR EACH ROW
    WHEN (OLD.confirmado_em IS NULL AND NEW.confirmado_em IS NOT NULL)
    EXECUTE FUNCTION registrar_confirmacao_do_pedido();

REVOKE EXECUTE ON FUNCTION
    exigir_vaga_aberta_para_o_agente(),
    auditar_escrita_do_agente(),
    registrar_confirmacao_do_pedido()
    FROM PUBLIC;

CREATE VIEW historico_versao_curriculo WITH (security_invoker = true) AS
SELECT
    vc.id,
    vc.vaga_id,
    vc.numero,
    vc.familia,
    vc.idioma,
    vc.nivel,
    vc.origem,
    vc.hash_pdf,
    vc.prompt_versao,
    vc.modelo,
    vc.caminho_tex,
    vc.caminho_pdf,
    vc.validacao,
    vc.paginas,
    vc.linhas_livres,
    vc.protegida,
    vc.criada_em,
    EXISTS (
        SELECT 1 FROM aprovacao a
        WHERE a.versao_id = vc.id
          AND a.invalidada_em IS NULL
          AND (a.consumida_em IS NOT NULL OR a.expira_em > now())
          AND (
              vc.numero = (SELECT MAX(u.numero) FROM versao_curriculo u WHERE u.vaga_id = vc.vaga_id)
              OR EXISTS (SELECT 1 FROM candidatura c WHERE c.versao_id = vc.id)
          )
    ) AS aprovada,
    EXISTS (SELECT 1 FROM candidatura c WHERE c.versao_id = vc.id) AS enviada,
    vc.agente,
    (
        SELECT e.entregue_em FROM entrega_agente e
        WHERE e.vaga_id = vc.vaga_id AND e.versao_id = vc.id
    ) AS entregue_em
FROM versao_curriculo vc
WHERE vc.vaga_id IS NOT NULL;

COMMIT;
