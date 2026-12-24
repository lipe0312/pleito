BEGIN;

SET search_path TO pleito, public;

INSERT INTO transicao_estado_vaga (origem, destino) VALUES
    ('triada', 'aguardando_aprovacao'),
    ('pontuada', 'aguardando_aprovacao'),
    ('aprovada', 'rejeitada_pelo_filipe');

CREATE TABLE rejeicao_vaga (
    id        bigserial PRIMARY KEY,
    vaga_id   bigint NOT NULL REFERENCES vaga(id) ON DELETE CASCADE,
    versao_id bigint NOT NULL REFERENCES versao_curriculo(id) ON DELETE CASCADE,
    motivo    text NOT NULL,
    criada_em timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT rejeicao_com_motivo CHECK (motivo ~ '[^[:space:]]')
);

CREATE INDEX rejeicao_vaga_por_vaga ON rejeicao_vaga (vaga_id);

CREATE FUNCTION vaga_tem_aprovacao_valida(alvo bigint) RETURNS boolean
    LANGUAGE plpgsql
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM aprovacao a
        JOIN versao_curriculo vc ON vc.id = a.versao_id AND vc.vaga_id = a.vaga_id
        WHERE a.vaga_id = alvo
          AND a.invalidada_em IS NULL
          AND (a.consumida_em IS NOT NULL OR a.expira_em > now())
          AND vc.numero = (SELECT MAX(numero) FROM versao_curriculo WHERE vaga_id = alvo)
    );
END
$$;

CREATE FUNCTION exigir_decisao_aberta_na_aprovacao() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
DECLARE
    v_estado estado_vaga;
    v_validacao jsonb;
BEGIN
    SELECT estado INTO v_estado FROM vaga
    WHERE id = NEW.vaga_id AND motivo_descarte IS NULL
    FOR NO KEY UPDATE;
    IF v_estado IS NULL OR v_estado NOT IN ('aguardando_aprovacao', 'aprovada') THEN
        RAISE EXCEPTION 'aprovacao recusada: a vaga % nao aguarda decisao', NEW.vaga_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF vaga_tem_aprovacao_valida(NEW.vaga_id) THEN
        RAISE EXCEPTION 'aprovacao recusada: a vaga % ja tem aprovacao valida', NEW.vaga_id
            USING ERRCODE = 'unique_violation';
    END IF;
    SELECT validacao INTO v_validacao FROM versao_curriculo WHERE id = NEW.versao_id;
    IF v_validacao ->> 'aprovado' IS DISTINCT FROM 'true'
        OR COALESCE(v_validacao -> 'bloqueios', '[]'::jsonb) <> '[]'::jsonb
    THEN
        RAISE EXCEPTION 'aprovacao recusada: a versao nao passou no validador'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER aprovacao_decisao_aberta
    BEFORE INSERT ON aprovacao
    FOR EACH ROW EXECUTE FUNCTION exigir_decisao_aberta_na_aprovacao();

CREATE FUNCTION levar_vaga_a_aprovada() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    IF NEW.consumida_em IS NULL AND NEW.invalidada_em IS NULL AND NEW.expira_em > now() THEN
        UPDATE vaga SET estado = 'aprovada'
        WHERE id = NEW.vaga_id AND estado = 'aguardando_aprovacao';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER aprovacao_leva_a_aprovada
    AFTER INSERT ON aprovacao
    FOR EACH ROW EXECUTE FUNCTION levar_vaga_a_aprovada();

CREATE FUNCTION exigir_decisao_aberta_na_rejeicao() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
DECLARE
    v_estado estado_vaga;
BEGIN
    SELECT estado INTO v_estado FROM vaga WHERE id = NEW.vaga_id FOR NO KEY UPDATE;
    IF v_estado IS NULL OR v_estado NOT IN ('aguardando_aprovacao', 'aprovada') THEN
        RAISE EXCEPTION 'rejeicao recusada: a vaga % nao aguarda decisao', NEW.vaga_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF v_estado = 'aprovada' AND vaga_tem_aprovacao_valida(NEW.vaga_id) THEN
        RAISE EXCEPTION 'rejeicao recusada: a vaga % tem aprovacao valida', NEW.vaga_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM versao_curriculo vc
        WHERE vc.id = NEW.versao_id
          AND vc.vaga_id = NEW.vaga_id
          AND vc.numero = (SELECT MAX(numero) FROM versao_curriculo WHERE vaga_id = NEW.vaga_id)
    ) THEN
        RAISE EXCEPTION 'rejeicao recusada: a versao nao e a ultima da vaga %', NEW.vaga_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER rejeicao_vaga_decisao_aberta
    BEFORE INSERT ON rejeicao_vaga
    FOR EACH ROW EXECUTE FUNCTION exigir_decisao_aberta_na_rejeicao();

CREATE FUNCTION levar_vaga_a_rejeitada() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    UPDATE vaga SET estado = 'rejeitada_pelo_filipe' WHERE id = NEW.vaga_id;
    RETURN NEW;
END
$$;

CREATE TRIGGER rejeicao_vaga_leva_a_rejeitada
    AFTER INSERT ON rejeicao_vaga
    FOR EACH ROW EXECUTE FUNCTION levar_vaga_a_rejeitada();

CREATE FUNCTION levar_versao_nova_a_aprovacao() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    UPDATE vaga SET estado = 'aguardando_aprovacao'
    WHERE id = NEW.vaga_id
      AND estado IN ('triada', 'pontuada', 'variante_gerada')
      AND motivo_descarte IS NULL;
    RETURN NEW;
END
$$;

CREATE TRIGGER versao_curriculo_leva_a_aprovacao
    AFTER INSERT ON versao_curriculo
    FOR EACH ROW EXECUTE FUNCTION levar_versao_nova_a_aprovacao();

CREATE OR REPLACE FUNCTION validar_transicao_de_estado_da_vaga() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM transicao_estado_vaga WHERE origem = OLD.estado AND destino = NEW.estado
    ) THEN
        RAISE EXCEPTION 'transicao de estado recusada: % para %', OLD.estado, NEW.estado
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.estado = 'aprovada' AND NOT EXISTS (
        SELECT 1
        FROM aprovacao a
        JOIN versao_curriculo vc ON vc.id = a.versao_id
        WHERE a.vaga_id = NEW.id
          AND a.consumida_em IS NULL
          AND a.invalidada_em IS NULL
          AND a.expira_em > now()
          AND a.hash_aprovado = vc.hash_pdf
          AND vc.numero = (SELECT MAX(numero) FROM versao_curriculo WHERE vaga_id = NEW.id)
    ) THEN
        RAISE EXCEPTION 'transicao de estado recusada: aprovada exige aprovacao valida e nao consumida da ultima versao'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.estado IN ('aplicada_aguardando_confirmacao', 'aplicada_confirmada', 'aplicada_nao_confirmada')
        AND NOT EXISTS (SELECT 1 FROM candidatura WHERE vaga_id = NEW.id)
    THEN
        RAISE EXCEPTION 'transicao de estado recusada: aplicada exige candidatura da vaga'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.estado = 'rejeitada_pelo_filipe'
        AND NOT EXISTS (SELECT 1 FROM rejeicao_vaga WHERE vaga_id = NEW.id)
    THEN
        RAISE EXCEPTION 'transicao de estado recusada: rejeitada pelo Filipe exige rejeicao registrada'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;

UPDATE vaga v
SET estado = 'aguardando_aprovacao'
WHERE v.estado IN ('triada', 'pontuada', 'variante_gerada')
  AND v.motivo_descarte IS NULL
  AND EXISTS (SELECT 1 FROM versao_curriculo WHERE vaga_id = v.id);

REVOKE EXECUTE ON FUNCTION
    vaga_tem_aprovacao_valida(bigint),
    exigir_decisao_aberta_na_aprovacao(),
    levar_vaga_a_aprovada(),
    exigir_decisao_aberta_na_rejeicao(),
    levar_vaga_a_rejeitada(),
    levar_versao_nova_a_aprovacao()
    FROM PUBLIC;

UPDATE pendencia p
SET resolvida_em = now()
WHERE p.categoria = 'gupy_manual'
  AND p.resolvida_em IS NULL
  AND EXISTS (
      SELECT 1 FROM pendencia antiga
      WHERE antiga.vaga_id = p.vaga_id
        AND antiga.categoria = p.categoria
        AND antiga.resolvida_em IS NULL
        AND antiga.id < p.id
  );

CREATE UNIQUE INDEX pendencia_gupy_aberta
    ON pendencia (vaga_id, categoria)
    WHERE resolvida_em IS NULL AND categoria = 'gupy_manual';

CREATE TABLE aplicacao_manual (
    pendencia_id bigint PRIMARY KEY REFERENCES pendencia(id) ON DELETE CASCADE,
    aprovacao_id bigint NOT NULL REFERENCES aprovacao(id) ON DELETE CASCADE,
    criada_em    timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION registrar_aplicacao_manual() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
DECLARE
    v_vaga bigint;
    v_aprovacao bigint;
    v_versao bigint;
BEGIN
    SELECT vaga_id INTO v_vaga FROM pendencia WHERE id = NEW.pendencia_id;
    PERFORM 1 FROM vaga WHERE id = v_vaga FOR NO KEY UPDATE;
    PERFORM 1 FROM pendencia
    WHERE id = NEW.pendencia_id AND categoria = 'gupy_manual' AND resolvida_em IS NULL
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'pendencia ja resolvida ou de outra categoria'
            USING ERRCODE = 'unique_violation';
    END IF;
    SELECT a.id, a.versao_id INTO v_aprovacao, v_versao
    FROM aprovacao a
    JOIN versao_curriculo vc ON vc.id = a.versao_id AND vc.vaga_id = a.vaga_id
    WHERE a.vaga_id = v_vaga
      AND a.consumida_em IS NULL
      AND a.invalidada_em IS NULL
      AND a.expira_em > now()
      AND a.hash_aprovado = vc.hash_pdf
      AND vc.numero = (SELECT max(numero) FROM versao_curriculo WHERE vaga_id = v_vaga)
    ORDER BY a.id DESC
    LIMIT 1
    FOR UPDATE OF a;
    IF NOT FOUND OR v_aprovacao <> NEW.aprovacao_id THEN
        RAISE EXCEPTION 'a aprovacao informada nao e a valida da vaga'
            USING ERRCODE = 'check_violation';
    END IF;
    UPDATE aprovacao SET consumida_em = now() WHERE id = v_aprovacao;
    INSERT INTO candidatura (vaga_id, versao_id, aprovacao_id, plataforma, manual)
    VALUES (v_vaga, v_versao, v_aprovacao, 'gupy', true);
    UPDATE vaga SET estado = 'aplicada_aguardando_confirmacao'
    WHERE id = v_vaga AND estado = 'aprovada';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'vaga fora de aprovada' USING ERRCODE = 'check_violation';
    END IF;
    UPDATE pendencia SET resolvida_em = now() WHERE id = NEW.pendencia_id;
    INSERT INTO auditoria (ator, acao, entidade, entidade_id, depois)
    VALUES (
        'painel', 'marcar_aplicada_manual', 'pendencia', NEW.pendencia_id::text,
        jsonb_build_object('vaga_id', v_vaga, 'aprovacao_id', v_aprovacao)
    );
    RETURN NEW;
END
$$;

CREATE TRIGGER aplicacao_manual_registra
    AFTER INSERT ON aplicacao_manual
    FOR EACH ROW EXECUTE FUNCTION registrar_aplicacao_manual();

CREATE FUNCTION abrir_pendencia_do_agente(alvo bigint, quem nome_agente) RETURNS void
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path TO pleito, pg_temp
AS $$
DECLARE
    nova bigint;
BEGIN
    PERFORM 1
    FROM vaga
    WHERE id = alvo
      AND estado IN ('triada', 'pontuada', 'variante_gerada', 'aguardando_aprovacao')
    FOR NO KEY UPDATE;
    IF NOT FOUND OR EXISTS (
        SELECT 1
        FROM pendencia
        WHERE vaga_id = alvo AND categoria = 'limite_do_agente' AND resolvida_em IS NULL
    ) THEN
        RETURN;
    END IF;
    INSERT INTO pendencia (vaga_id, categoria, detalhe)
    VALUES (
        alvo, 'limite_do_agente', 'O agente usou todas as tentativas de curriculo desta vaga.'
    )
    RETURNING id INTO nova;
    INSERT INTO auditoria (ator, acao, entidade, entidade_id, depois)
    VALUES (
        'agente:' || quem, 'abrir_pendencia', 'pendencia', nova::text,
        jsonb_build_object('vaga_id', alvo, 'categoria', 'limite_do_agente')
    );
END
$$;

REVOKE EXECUTE ON FUNCTION abrir_pendencia_do_agente(bigint, nome_agente) FROM PUBLIC;

COMMIT;
