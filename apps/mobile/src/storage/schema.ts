export const queueSchema = `
  CREATE TABLE IF NOT EXISTS sync_sequence (
    device_id TEXT PRIMARY KEY NOT NULL,
    last_seq INTEGER NOT NULL
  );
  CREATE TABLE IF NOT EXISTS sync_queue (
    device_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    client_op_id TEXT NOT NULL,
    body TEXT NOT NULL,
    result TEXT,
    PRIMARY KEY (device_id, seq),
    UNIQUE (device_id, client_op_id)
  );
  CREATE TABLE IF NOT EXISTS photo_queue (
    device_id TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    uri TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    PRIMARY KEY (device_id, photo_id)
  );
  CREATE TABLE IF NOT EXISTS photo_upload_failures (
    device_id TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    retry_after INTEGER NOT NULL,
    PRIMARY KEY (device_id, photo_id)
  );
  CREATE TABLE IF NOT EXISTS consent_queue (
    device_id TEXT NOT NULL,
    intent_id TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (device_id, intent_id)
  );
  CREATE TABLE IF NOT EXISTS walk_sessions (
    id TEXT PRIMARY KEY NOT NULL,
    device_id TEXT NOT NULL,
    zone_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    active INTEGER NOT NULL,
    UNIQUE (device_id, zone_id)
  );
  CREATE UNIQUE INDEX IF NOT EXISTS one_active_walk ON walk_sessions(active) WHERE active = 1;
  CREATE TABLE IF NOT EXISTS walk_fixes (
    walk_id TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (walk_id, captured_at)
  );
  CREATE TABLE IF NOT EXISTS zone_cache (
    device_id TEXT NOT NULL,
    zone_id TEXT NOT NULL,
    cursor TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (device_id, zone_id)
  );
`;
