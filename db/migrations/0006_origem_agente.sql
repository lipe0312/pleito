BEGIN;

SET search_path TO pleito, public;

ALTER TYPE origem_versao ADD VALUE IF NOT EXISTS 'agente';

COMMIT;
