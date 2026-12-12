import { useEffect, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { QrCode } from './QrCode';
import { ZoneAdmin } from './ZoneAdmin';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

type Schema = components['schemas'];
const roles: Schema['StaffRole'][] = ['mapper', 'reviewer', 'dispatcher', 'admin'];

export function AdminTools({ origin, token }: { origin: string; token: string }) {
  const api = createDoorstepClient(origin);
  const headers = { Authorization: 'Bearer ' + token };
  const [accounts, setAccounts] = useState<Schema['Account'][]>([]);
  const [zones, setZones] = useState<Schema['Zone'][]>([]);
  const [devices, setDevices] = useState<Schema['Device'][]>([]);
  const [audit, setAudit] = useState<Schema['AuditEntry'][]>([]);
  const [address, setAddress] = useState<Schema['PublicAddress']>();
  const [selected, select] = useState('');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const account = accounts.find(item => item.id === selected);

  async function load(signal?: AbortSignal) {
    const options = { headers, signal };
    const [staff, scoped, hardware, history, publicAddress] = await Promise.all([
      api.GET('/accounts', options), api.GET('/zones', options), api.GET('/devices', options),
      api.GET('/audit', { ...options, params: { query: { limit: 12 } } }), api.GET('/admin/public-address', options),
    ]);
    if (signal?.aborted) return;
    if (staff.data) setAccounts(staff.data);
    if (scoped.data) setZones(scoped.data);
    if (hardware.data) setDevices(hardware.data.data);
    if (history.data) setAudit(history.data.data);
    if (publicAddress.data) setAddress(publicAddress.data);
    if (!staff.data || !scoped.data || !hardware.data || !history.data) setStatus('Some administrative data could not be loaded.');
  }

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).catch(() => { if (!controller.signal.aborted) setStatus('Could not open administration.'); });
    return () => controller.abort();
  }, [origin, token]);

  async function work(task: () => Promise<void>) {
    setBusy(true);
    setStatus('');
    try { await task(); }
    catch { setStatus('The server could not confirm the change. Refresh before retrying.'); }
    finally { setBusy(false); }
  }

  function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    void work(async () => {
      const role = roles.find(item => item === values.get('role'));
      if (!role) return;
      const { data, error } = await api.POST('/accounts', {
        headers, params: { header: { 'Idempotency-Key': crypto.randomUUID() } },
        body: { username: String(values.get('username')).trim(), initialPassword: String(values.get('password')),
          role, zoneIds: values.getAll('zones').map(String) },
      });
      if (data) { form.reset(); select(data.id); await load(); } else setStatus(messageForError(error?.error?.code));
    });
  }

  function update(event: FormEvent<HTMLFormElement>, accountId: string) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    void work(async () => {
      const { data, error } = await api.PATCH('/accounts/{accountId}', {
        headers, params: { path: { accountId } }, body: {
          role: roles.find(item => item === values.get('role')), zoneIds: values.getAll('zones').map(String),
          status: values.get('status') === 'disabled' ? 'disabled' : 'active',
        },
      });
      if (data) { await load(); setStatus('Account updated.'); }
      else setStatus(messageForError(error?.error?.code));
    });
  }

  return <section aria-label="Administration">
    <h2>Administration</h2>
    <button disabled={busy} onClick={() => void work(load)}>Refresh</button>
    {address && <div>
      <p>Enrollment address · <a href={address.baseUrl}>{address.baseUrl}</a></p>
      <QrCode value={address.baseUrl} label="QR code for the enrollment address" />
    </div>}
    <details>
      <summary>Invite staff</summary>
      <form onSubmit={invite}>
        <label>Username<input name="username" required minLength={3} maxLength={32} /></label>
        <label>Initial password<input name="password" required minLength={10} type="password" autoComplete="new-password" /></label>
        <label>Role<select name="role">{roles.map(role => <option key={role}>{role}</option>)}</select></label>
        <fieldset><legend>Assigned zones</legend>{zones.map(zone => <label key={zone.id}>
          <input type="checkbox" name="zones" value={zone.id} />{zone.name}
        </label>)}</fieldset>
        <button disabled={busy}>Create account</button>
      </form>
    </details>
    <label>Staff account<select value={selected} onChange={event => select(event.target.value)}>
      <option value="">Select staff</option>
      {accounts.map(item => <option key={item.id} value={item.id}>{item.username} · {item.role}</option>)}
    </select></label>
    {account && <form key={JSON.stringify(account)} onSubmit={event => update(event, account.id)}>
      <label>Role<select name="role" defaultValue={account.role}>{roles.map(role => <option key={role}>{role}</option>)}</select></label>
      <label>Status<select name="status" defaultValue={account.status}><option>active</option><option>disabled</option></select></label>
      <fieldset><legend>Assigned zones</legend>{zones.map(zone => <label key={zone.id}>
        <input type="checkbox" name="zones" value={zone.id} defaultChecked={account.zoneIds.includes(zone.id)} />{zone.name}
      </label>)}</fieldset>
      <button disabled={busy}>Save account</button>
    </form>}
    <ZoneAdmin origin={origin} token={token} zones={zones} reload={load} />
    <h3>Devices</h3>
    <ul>{devices.map(device => <li key={device.id}>
      {device.label} · {device.status}{device.status === 'active' && <button disabled={busy} onClick={() => {
        if (!window.confirm('Revoke this device’s access? Unsynced work will remain on the device.')) return;
        void work(async () => {
          const result = await api.POST('/devices/{deviceId}/revoke', {
            headers, params: { path: { deviceId: device.id }, header: { 'Idempotency-Key': crypto.randomUUID() } },
          });
          if (result.data) {
            await load();
            const { pendingOps, pendingPhotos, pendingConsents } = result.data.atRisk;
            setStatus('Device revoked. At last report · ' + pendingOps + ' operations, ' +
              pendingPhotos + ' photos, ' + pendingConsents + ' consent records.');
          } else setStatus(messageForError(result.error?.error?.code));
        });
      }}>Revoke</button>}
    </li>)}</ul>
    <h3>Recent audit</h3>
    <ul>{audit.map(item => <li key={item.id}>{new Date(item.at).toLocaleString()} · {item.action} · {item.targetType}</li>)}</ul>
    {status && <p role="status">{status}</p>}
  </section>;
}