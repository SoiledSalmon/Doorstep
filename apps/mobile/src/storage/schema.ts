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
  CREATE TABLE IF NOT EXISTS consent_queue (
    device_id TEXT NOT NULL,
    intent_id TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (device_id, intent_id)
  );
  CREATE TABLE IF NOT EXISTS zone_cache (
    device_id TEXT NOT NULL,
    zone_id TEXT NOT NULL,
    cursor TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (device_id, zone_id)
  );
`;
