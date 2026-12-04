-- V25__reference_note.sql — reference module table.
-- Next free migration after V24 (V4 and V5 were never used).
-- Additive. source_turn_id points at conversations.id.
-- Dropping this table does not delete conversation rows.
-- Deleting a conversation removes only the notes that pointed at it.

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
