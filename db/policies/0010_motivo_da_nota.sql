BEGIN;

SET search_path TO pleito, public;

REVOKE ALL PRIVILEGES ON motivo_da_nota
    FROM PUBLIC, pleito_app, pleito_painel, pleito_leitura, pleito_chat, pleito_agente;
GRANT SELECT ON motivo_da_nota TO pleito_agente;

COMMIT;
