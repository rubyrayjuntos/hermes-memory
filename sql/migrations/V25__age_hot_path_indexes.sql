-- V25__age_hot_path_indexes.sql — index the per-turn graph and job lookups
--
-- A long ingest got slower as the database grew (Ray's full LongMemEval-500
-- run, shard 0: 73.7 ms/turn at question 1, 1659.5 ms/turn at question 96).
-- pg_stat_user_tables on that eval database showed sequential scans on every
-- table the turn write path touches: "Turn" 1.33M seq scans / 51.2B tuples
-- read, "Session" 1.09M / 6.5B, and no index use at all on the IN_SESSION
-- and NEXT edge tables. What each turn runs, and what serves it now:
--
--  1. MERGE (v:Turn {name: $p0}) / MERGE (v:Session {name: $p0}).
--     AGE 1.6 compiles the property map to `properties @> '{"name": ...}'`.
--     The GIN indexes from V1 (idx_turn_props, idx_session_props) serve it;
--     nothing new is needed.
--
--  2. Edge MERGE (store_merge.merge_edges_batched / age_cypher.edge_merge_body):
--       MATCH (a), (b) WHERE id(a) = X AND id(b) = Y MERGE (a)-[e:NEXT]->(b)
--     AGE 1.6 compiles `id(a) = X` on an unlabelled node to
--       age_id(_agtype_build_vertex(id, _label_name(<graph oid>, id), properties)) = X
--     on EVERY vertex label table. The btree on the plain `id` column cannot
--     serve that expression, so every edge write read the whole Turn and
--     Session tables twice. All three functions are IMMUTABLE, so an
--     expression index on exactly that expression (idx_<label>_vid) turns
--     each lookup into an index scan. The graph oid is read at migrate time.
--
--  3. The MERGE's existence check joins the edge table on start_id / end_id.
--     V1 indexed those columns only for the labels it created; NEXT,
--     IN_SESSION and ABOUT are created at runtime and had no index at all.
--
--  4. durable_job: job_claim() first fails out exhausted jobs with
--       WHERE kind = $1 AND attempts >= $2 AND (status IN ('pending','retryable')
--             OR (status = 'leased' AND lease_expires_at < now()))
--     on every claim call. No index matched it, so each call read the whole
--     table (done rows included). idx_durable_job_live_attempts is partial on
--     the live statuses, like idx_durable_job_claimable.
--
--  5. conversations: the per-turn lookups previous_turn_before(), the
--     reply-pairing query and the 10-minute dedupe all filter on
--     (agent_identity, session_id) and order by ts / id; only
--     (agent_identity, id) was indexed, so with one owner they read that
--     owner's whole history. idx_conversations_owner_session_ts covers them.
--
-- Labels are created when missing so this runs on a fresh AGE database.
-- Idempotent: guarded label creation, CREATE INDEX IF NOT EXISTS.
-- Production (hermes_memory_installed) gets this only through the operator's
-- own backup + counts + confirm upgrade flow.

CREATE EXTENSION IF NOT EXISTS age;
LOAD 'age';
SET search_path = ag_catalog, "$user", public;

DO $$ BEGIN
    PERFORM create_graph('hermes_knowledge');
EXCEPTION WHEN duplicate_object THEN NULL;
            WHEN duplicate_schema THEN NULL;
            WHEN OTHERS THEN
                IF SQLERRM LIKE '%already exists%' THEN NULL; ELSE RAISE; END IF;
END $$;

DO $$ BEGIN PERFORM create_vlabel('hermes_knowledge', 'Turn'); EXCEPTION WHEN duplicate_object THEN NULL; WHEN OTHERS THEN IF SQLERRM LIKE '%already exists%' THEN NULL; ELSE RAISE; END IF; END $$;
DO $$ BEGIN PERFORM create_vlabel('hermes_knowledge', 'Session'); EXCEPTION WHEN duplicate_object THEN NULL; WHEN OTHERS THEN IF SQLERRM LIKE '%already exists%' THEN NULL; ELSE RAISE; END IF; END $$;
DO $$ BEGIN PERFORM create_vlabel('hermes_knowledge', 'Concept'); EXCEPTION WHEN duplicate_object THEN NULL; WHEN OTHERS THEN IF SQLERRM LIKE '%already exists%' THEN NULL; ELSE RAISE; END IF; END $$;
DO $$ BEGIN PERFORM create_elabel('hermes_knowledge', 'NEXT'); EXCEPTION WHEN duplicate_object THEN NULL; WHEN OTHERS THEN IF SQLERRM LIKE '%already exists%' THEN NULL; ELSE RAISE; END IF; END $$;
DO $$ BEGIN PERFORM create_elabel('hermes_knowledge', 'IN_SESSION'); EXCEPTION WHEN duplicate_object THEN NULL; WHEN OTHERS THEN IF SQLERRM LIKE '%already exists%' THEN NULL; ELSE RAISE; END IF; END $$;
DO $$ BEGIN PERFORM create_elabel('hermes_knowledge', 'ABOUT'); EXCEPTION WHEN duplicate_object THEN NULL; WHEN OTHERS THEN IF SQLERRM LIKE '%already exists%' THEN NULL; ELSE RAISE; END IF; END $$;

-- 2 + 3: every vertex label gets the id(v) expression index (an unlabelled
-- MATCH scans all of them); every edge label gets start_id / end_id / id.
-- Every label table is ANALYZEd here. Autovacuum never analyzes a table that
-- stays empty, and the planner assumes ~10 pages for a never-analyzed one;
-- across the ~15 mostly empty vertex labels that inflates the endpoint
-- estimate enough to pick a hash join that reads the whole edge table.
-- Analyzed, an empty label costs nothing and the edge check is an index scan.
DO $$
DECLARE
    g   oid;
    lbl text;
BEGIN
    SELECT graphid INTO g FROM ag_catalog.ag_graph WHERE name = 'hermes_knowledge';
    FOR lbl IN
        SELECT name FROM ag_catalog.ag_label
         WHERE graph = g AND kind = 'v' AND name <> '_ag_label_vertex'
         ORDER BY name
    LOOP
        EXECUTE format(
            'CREATE INDEX IF NOT EXISTS %I ON hermes_knowledge.%I USING BTREE '
            '(ag_catalog.age_id(ag_catalog._agtype_build_vertex(id, '
            'ag_catalog._label_name(%s::oid, id), properties)))',
            'idx_' || lower(lbl) || '_vid', lbl, g);
        EXECUTE format('ANALYZE hermes_knowledge.%I', lbl);
    END LOOP;
    FOR lbl IN
        SELECT name FROM ag_catalog.ag_label
         WHERE graph = g AND kind = 'e' AND name <> '_ag_label_edge'
         ORDER BY name
    LOOP
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON hermes_knowledge.%I USING BTREE (start_id)',
                       'idx_' || lower(lbl) || '_start', lbl);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON hermes_knowledge.%I USING BTREE (end_id)',
                       'idx_' || lower(lbl) || '_end', lbl);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON hermes_knowledge.%I USING BTREE (id)',
                       'idx_' || lower(lbl) || '_id', lbl);
        EXECUTE format('ANALYZE hermes_knowledge.%I', lbl);
    END LOOP;
END
$$;

SET search_path = public;

-- 4
CREATE INDEX IF NOT EXISTS idx_durable_job_live_attempts ON durable_job (kind, attempts)
    WHERE status IN ('pending', 'leased', 'retryable');

-- 5
CREATE INDEX IF NOT EXISTS idx_conversations_owner_session_ts
    ON conversations (agent_identity, session_id, ts, id);

ANALYZE durable_job;
ANALYZE conversations;
