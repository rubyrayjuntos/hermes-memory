-- Reference module migration. Not part of sql/migrations.
-- Applied only when the module is enabled, then recorded in migration_history
-- as module:reference:V1. A core migrate does not run this file.
-- source_turn_id points at conversations.id.
-- Dropping this table does not delete conversation rows.

SET search_path = public;

CREATE TABLE IF NOT EXISTS reference_note (
    id BIGSERIAL PRIMARY KEY,
    source_turn_id BIGINT,
    body TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT reference_note_source_turn_fk
        FOREIGN KEY (source_turn_id) REFERENCES conversations (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_reference_note_source_turn
    ON reference_note (source_turn_id);
