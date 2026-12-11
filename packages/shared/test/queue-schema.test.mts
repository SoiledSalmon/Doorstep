import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, rmdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import { queueSchema } from '../../../apps/mobile/src/storage/schema.ts';

test('SY-04 queue survives a database reopen without reusing an acknowledged sequence', () => {
  const directory = mkdtempSync(join(tmpdir(), 'doorstep-queue-'));
  const path = join(directory, 'doorstep.sqlite');
  try {
    const first = new DatabaseSync(path);
    first.exec(queueSchema);
    first.exec("INSERT INTO sync_sequence VALUES ('mapper-a', 2), ('mapper-b', 1)");
    first.exec("INSERT INTO sync_queue VALUES ('mapper-a', 1, 'one', '{}', NULL), ('mapper-a', 2, 'two', '{}', NULL), ('mapper-b', 1, 'one', '{}', NULL)");
    first.exec("DELETE FROM sync_queue WHERE device_id = 'mapper-a' AND client_op_id = 'one'");
    first.close();

    const restarted = new DatabaseSync(path);
    try {
      restarted.exec(queueSchema);
      assert.equal(restarted.prepare("SELECT seq FROM sync_queue WHERE device_id = 'mapper-a'").get()?.seq, 2);
      assert.equal(restarted.prepare("SELECT seq FROM sync_queue WHERE device_id = 'mapper-b'").get()?.seq, 1);
      restarted.exec("DELETE FROM sync_queue WHERE device_id = 'mapper-a'");
      const next = restarted.prepare("UPDATE sync_sequence SET last_seq = last_seq + 1 WHERE device_id = 'mapper-a' RETURNING last_seq").get();
      assert.equal(next?.last_seq, 3);
      restarted.exec("INSERT INTO consent_queue VALUES ('mapper-a', 'privacy', '{}')");
      assert.equal(restarted.prepare("SELECT count(*) AS count FROM sync_queue WHERE device_id = 'mapper-a'").get()?.count, 0);
    } finally {
      restarted.close();
    }
  } finally {
    rmSync(path, { force: true });
    rmdirSync(directory);
  }
});
