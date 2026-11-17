PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS repo (
  id       INTEGER PRIMARY KEY,
  identity TEXT UNIQUE NOT NULL,
  path     TEXT NOT NULL,
  added_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS item (
  id          INTEGER PRIMARY KEY,
  revision    INTEGER NOT NULL DEFAULT 1,
  key         TEXT UNIQUE NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('project','epic','story','task')),
  parent_id   INTEGER REFERENCES item(id) ON DELETE CASCADE,
  path        TEXT NOT NULL,
  repo_id     INTEGER REFERENCES repo(id),
  title       TEXT NOT NULL,
  body        TEXT NOT NULL DEFAULT '',
  type        TEXT,
  status      TEXT NOT NULL DEFAULT 'backlog'
              CHECK (status IN ('backlog','working','waiting','done','dropped')),
  test_target TEXT,
  test_status TEXT NOT NULL DEFAULT 'none'
              CHECK (test_status IN ('none','red','green')),
  test_ran_at TEXT,
  last_check  TEXT,
  priority    INTEGER NOT NULL DEFAULT 0,
  position    REAL NOT NULL DEFAULT 0,
  due         TEXT,
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL,
  done_at     TEXT,
  claim_owner      TEXT,
  claim_session    TEXT,
  claim_token      TEXT,
  claim_expires_at TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS item_parent ON item(parent_id);
CREATE INDEX IF NOT EXISTS item_path   ON item(path);
CREATE INDEX IF NOT EXISTS item_status ON item(status);

CREATE TABLE IF NOT EXISTS note (
  id         INTEGER PRIMARY KEY,
  slug       TEXT UNIQUE NOT NULL,
  title      TEXT NOT NULL,
  body       TEXT NOT NULL DEFAULT '',
  kind       TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS goal (
  id         INTEGER PRIMARY KEY,
  slug       TEXT UNIQUE NOT NULL,
  title      TEXT NOT NULL,
  body       TEXT NOT NULL DEFAULT '',
  measure    TEXT,
  target     TEXT,
  status     TEXT NOT NULL DEFAULT 'active'
             CHECK (status IN ('active','met','missed','abandoned')),
  accountability TEXT,
  checkin_cadence TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS link (
  id         INTEGER PRIMARY KEY,
  src_type   TEXT NOT NULL CHECK (src_type IN ('item','note','goal')),
  src_id     INTEGER NOT NULL,
  dst_type   TEXT NOT NULL CHECK (dst_type IN ('item','note','goal')),
  dst_id     INTEGER NOT NULL,
  predicate  TEXT NOT NULL CHECK (predicate IN
               ('advances','blocks','relates_to','documents','supersedes','duplicates')),
  created_at TEXT NOT NULL,
  UNIQUE (src_type, src_id, dst_type, dst_id, predicate)
) STRICT;

CREATE INDEX IF NOT EXISTS link_src ON link(src_type, src_id);
CREATE INDEX IF NOT EXISTS link_dst ON link(dst_type, dst_id);

CREATE TABLE IF NOT EXISTS event (
  id        INTEGER PRIMARY KEY,
  ts        TEXT NOT NULL,
  item_key  TEXT,
  note_slug TEXT,
  goal_slug TEXT,
  field     TEXT NOT NULL,
  old       TEXT,
  new       TEXT,
  actor     TEXT NOT NULL,
  CHECK (
       (item_key IS NOT NULL AND note_slug IS NULL     AND goal_slug IS NULL)
    OR (item_key IS NULL     AND note_slug IS NOT NULL AND goal_slug IS NULL)
    OR (item_key IS NULL     AND note_slug IS NULL     AND goal_slug IS NOT NULL)
  )
) STRICT;

CREATE INDEX IF NOT EXISTS event_ts   ON event(ts);
CREATE INDEX IF NOT EXISTS event_item ON event(item_key, ts);
CREATE INDEX IF NOT EXISTS event_note ON event(note_slug, ts);
CREATE INDEX IF NOT EXISTS event_goal ON event(goal_slug, ts);

-- COALESCE is load-bearing: with a NULL parent_id the subquery is NULL, so an
-- unguarded NOT(...) is NULL and the RAISE never fires. Fail closed instead.
CREATE TRIGGER IF NOT EXISTS item_hierarchy_ins BEFORE INSERT ON item
BEGIN
  SELECT RAISE(ABORT, 'invalid parent for kind')
  WHERE NOT COALESCE((
       (NEW.kind = 'project' AND NEW.parent_id IS NULL)
    OR (NEW.kind = 'epic'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
    OR (NEW.kind = 'story' AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
    OR (NEW.kind = 'task'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
  ), 0);
END;

CREATE TRIGGER IF NOT EXISTS item_hierarchy_upd BEFORE UPDATE OF parent_id, kind ON item
BEGIN
  SELECT RAISE(ABORT, 'invalid parent for kind')
  WHERE NOT COALESCE((
       (NEW.kind = 'project' AND NEW.parent_id IS NULL)
    OR (NEW.kind = 'epic'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
    OR (NEW.kind = 'story' AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
    OR (NEW.kind = 'task'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
  ), 0);
END;

CREATE TRIGGER IF NOT EXISTS link_gc_item AFTER DELETE ON item
BEGIN
  DELETE FROM link
   WHERE (src_type = 'item' AND src_id = OLD.id)
      OR (dst_type = 'item' AND dst_id = OLD.id);
END;

CREATE TRIGGER IF NOT EXISTS link_gc_note AFTER DELETE ON note
BEGIN
  DELETE FROM link
   WHERE (src_type = 'note' AND src_id = OLD.id)
      OR (dst_type = 'note' AND dst_id = OLD.id);
END;

CREATE TRIGGER IF NOT EXISTS link_gc_goal AFTER DELETE ON goal
BEGIN
  DELETE FROM link
   WHERE (src_type = 'goal' AND src_id = OLD.id)
      OR (dst_type = 'goal' AND dst_id = OLD.id);
END;

-- Labels are flat and user-defined. The hierarchy already provides structure;
-- a second tree in the labels would be two organizing systems competing.
CREATE TABLE IF NOT EXISTS label (
  id    INTEGER PRIMARY KEY,
  name  TEXT UNIQUE NOT NULL,
  color TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS item_label (
  item_id  INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  label_id INTEGER NOT NULL REFERENCES label(id) ON DELETE CASCADE,
  PRIMARY KEY (item_id, label_id)
) STRICT;

CREATE TABLE IF NOT EXISTS note_label (
  note_id  INTEGER NOT NULL REFERENCES note(id) ON DELETE CASCADE,
  label_id INTEGER NOT NULL REFERENCES label(id) ON DELETE CASCADE,
  PRIMARY KEY (note_id, label_id)
) STRICT;

CREATE INDEX IF NOT EXISTS item_label_label ON item_label(label_id);
CREATE INDEX IF NOT EXISTS note_label_label ON note_label(label_id);

CREATE VIRTUAL TABLE IF NOT EXISTS item_fts USING fts5(
  title, body, key UNINDEXED,
  content='item', content_rowid='id', tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS item_fts_ins AFTER INSERT ON item BEGIN
  INSERT INTO item_fts (rowid, title, body, key) VALUES (NEW.id, NEW.title, NEW.body, NEW.key);
END;
CREATE TRIGGER IF NOT EXISTS item_fts_del AFTER DELETE ON item BEGIN
  INSERT INTO item_fts (item_fts, rowid, title, body, key)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.key);
END;
CREATE TRIGGER IF NOT EXISTS item_fts_upd AFTER UPDATE ON item BEGIN
  INSERT INTO item_fts (item_fts, rowid, title, body, key)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.key);
  INSERT INTO item_fts (rowid, title, body, key) VALUES (NEW.id, NEW.title, NEW.body, NEW.key);
END;

CREATE VIRTUAL TABLE IF NOT EXISTS note_fts USING fts5(
  title, body, slug UNINDEXED,
  content='note', content_rowid='id', tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS note_fts_ins AFTER INSERT ON note BEGIN
  INSERT INTO note_fts (rowid, title, body, slug) VALUES (NEW.id, NEW.title, NEW.body, NEW.slug);
END;
CREATE TRIGGER IF NOT EXISTS note_fts_del AFTER DELETE ON note BEGIN
  INSERT INTO note_fts (note_fts, rowid, title, body, slug)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.slug);
END;
CREATE TRIGGER IF NOT EXISTS note_fts_upd AFTER UPDATE ON note BEGIN
  INSERT INTO note_fts (note_fts, rowid, title, body, slug)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.slug);
  INSERT INTO note_fts (rowid, title, body, slug) VALUES (NEW.id, NEW.title, NEW.body, NEW.slug);
END;

-- No SCHEMA_VERSION bump: a v3 store re-runs this file on every write open, so the table appears without one.
-- trigger: the hook that made the call, NULL for a direct one; kept apart from actor. A store
-- created before the column gains it from db.ensure_recall_trigger, also with no bump.
-- (Comments stay outside the CREATE: SQLite rewrites that text on ALTER TABLE DROP COLUMN.)
CREATE TABLE IF NOT EXISTS recall_log (
  id       INTEGER PRIMARY KEY,
  ts       TEXT NOT NULL,
  actor    TEXT NOT NULL,
  mode     TEXT NOT NULL CHECK (mode IN ('recall','expand')),
  project  TEXT,
  anchor   TEXT,
  query    TEXT,
  returned TEXT NOT NULL,
  chars    INTEGER NOT NULL,
  trigger  TEXT CHECK (trigger IN ('session-start','first-prompt'))
) STRICT;

-- A memory is metadata over one note (statement = title, rationale = body).
-- Staleness is never stored; memory.STALE_SQL computes it at read time.
-- No SCHEMA_VERSION bump, for the same reason as recall_log above.
CREATE TABLE IF NOT EXISTS memory (
  note_id     INTEGER PRIMARY KEY REFERENCES note(id) ON DELETE CASCADE,
  revision    INTEGER NOT NULL DEFAULT 1,
  -- project_id is the project at write time; readers use memory.PROJECT_SQL, which
  -- follows scope_id's current path so moving a scope item moves its memory.
  project_id  INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  scope_id    INTEGER REFERENCES item(id) ON DELETE CASCADE,  -- NULL = project-wide
  state       TEXT NOT NULL CHECK (state IN ('proposed','current','rejected','superseded')),
  capture     TEXT NOT NULL CHECK (capture IN ('chat-approved','proposed')),
  source_type TEXT NOT NULL CHECK (source_type IN ('chat','item','note')),
  source_id   INTEGER,
  session     TEXT,
  excerpt     TEXT NOT NULL CHECK (length(excerpt) > 0),
  created_by  TEXT NOT NULL,
  created_at  TEXT NOT NULL,
  reviewed_by TEXT,
  reviewed_at TEXT,
  CHECK ((source_type = 'chat') = (source_id IS NULL)),
  CHECK (source_type != 'chat' OR session IS NOT NULL)
) STRICT;
CREATE INDEX IF NOT EXISTS memory_project ON memory(project_id, state);

-- App-owned terminal registry; native provider IDs are separate from task claims.
CREATE TABLE IF NOT EXISTS agent_session (
  id TEXT PRIMARY KEY,
  item_key TEXT NOT NULL REFERENCES item(key) ON DELETE CASCADE,
  provider TEXT NOT NULL CHECK (provider IN ('claude','codex','shell')),
  cwd TEXT NOT NULL,
  native_id TEXT,
  status TEXT NOT NULL CHECK (status IN ('running','stopped','exited','failed','interrupted')),
  task_key TEXT REFERENCES item(key) ON DELETE SET NULL,
  tasks TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  exit_code INTEGER,
  error TEXT
) STRICT;
CREATE INDEX IF NOT EXISTS agent_session_scope ON agent_session(item_key);
