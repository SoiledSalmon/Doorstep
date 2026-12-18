import { useEffect, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { normalizeCode } from '@doorstep/shared/codes';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';
import { browserPosition } from './LocationSharePage';
import { prepareEvidencePhoto } from './ResponderPage';
import { StandaloneShell } from './Shell';

type Body = components['schemas']['PublicReportInput'];
type Pending = { key: string; body: Body; jpg?: string };
const key = 'doorstep.public-report';
const categories: { value: Body['category']; label: string }[] = [
  { value: 'wrong_location', label: 'Wrong location' }, { value: 'structure_changed', label: 'Building changed' },
  { value: 'demolished', label: 'Building demolished' }, { value: 'entrance_wrong', label: 'Wrong entrance' },
  { value: 'service_issue', label: 'Service issue' }, { value: 'removal_request', label: 'Removal request' },
  { value: 'other', label: 'Other' },
];

export function PublicReportPage({ origin }: { origin: string }) {
  const api = createDoorstepClient(origin);
  const [pending, setPending] = useState<Pending>();
  const [position, setPosition] = useState<Body['position']>();
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');

  useEffect(() => {
    try {
      const saved = localStorage.getItem(key);
      if (saved) setPending(JSON.parse(saved));
    } catch {
      setStatus('The saved report could not be opened.');
    }
  }, []);

  async function send(intent: Pending) {
    setBusy(true);
    try {
      const response = await api.POST('/public/reports', {
        params: { header: { 'Idempotency-Key': intent.key } }, body: intent.body,
      });
      if (!response.data) {
        const replacement = response.error?.error?.details?.replacementCode;
        if (response.response.status === 422 || response.response.status === 404) {
          localStorage.removeItem(key);
          setPending(undefined);
        }
        setStatus(typeof replacement === 'string' ? 'This code has been retired. Use ' + replacement + '.'
          : messageForError(response.error?.error?.code));
        return;
      }
      if (intent.jpg && intent.body.photo && response.data.photoUploadToken) {
        const upload = await api.PUT('/public/reports/{reportId}/photo', {
          headers: { 'Content-Type': 'image/jpeg' },
          params: { path: { reportId: response.data.reportId }, header: {
            'X-Upload-Token': response.data.photoUploadToken, 'X-Content-Sha256': intent.body.photo.sha256,
          } },
          body: intent.jpg, bodySerializer: encoded => Uint8Array.from(atob(encoded), char => char.charCodeAt(0)),
        });
        if (!upload.response.ok) {
          setStatus('Report received. Retry to send the evidence photo.');
          return;
        }
      }
      localStorage.removeItem(key);
      setPending(undefined);
      setPosition(undefined);
      setStatus('Report received.');
    } catch {
      setStatus('The report is queued on this browser. Reconnect and retry.');
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const input = normalizeCode(String(values.get('code') ?? ''));
    if ('error' in input) {
      setStatus(messageForError(input.error));
      return;
    }
    const category = categories.find(item => item.value === values.get('category'));
    if (!category) return;
    setBusy(true);
    const intent: Pending = { key: crypto.randomUUID(), body: {
      code: input.code + (input.unit ? '/' + input.unit : ''), category: category.value,
      text: String(values.get('text') ?? '').trim() || undefined, position,
    } };
    try {
      const image = values.get('photo');
      if (image instanceof File && image.size) {
        const result = await prepareEvidencePhoto(image);
        intent.body.photo = result.declaration;
        intent.jpg = result.jpg;
      }
      localStorage.setItem(key, JSON.stringify(intent));
      setPending(intent);
      form.reset();
      await send(intent);
    } catch {
      setStatus('Could not save the report on this browser. Try selecting a smaller photo.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <StandaloneShell tag="Report" activeHref="/report">
      <main className="public-page">
        <span className="eyebrow">Location feedback · no sign-in needed</span>
        <h1>Report a location problem</h1>
        <p className="muted">Tell mappers when a building code, door, or footprint does not match the ground.</p>
        {pending ? <div className="actions"><button disabled={busy} onClick={() => void send(pending)}>Retry report</button></div> :
          <form onSubmit={event => void submit(event)}>
            <label>Building code and optional unit<input name="code" required maxLength={40} placeholder="RV-2GK9-9 / 2" /></label>
            <label>Problem<select name="category">{categories.map(item =>
              <option value={item.value} key={item.value}>{item.label}</option>)}</select></label>
            <label>Details<textarea name="text" maxLength={1000} placeholder="Keep names and phone numbers out of your report" /></label>
            <label>Evidence photo<input name="photo" type="file" accept="image/*" /></label>
            <div className="actions">
              <button type="button" className="ghost" disabled={busy} onClick={() => {
                setBusy(true);
                void browserPosition().then(point => { setPosition(point); setStatus('Position captured.'); })
                  .catch(() => setStatus('Position unavailable. You can still send the report.')).finally(() => setBusy(false));
              }}>{position ? 'Update position' : 'Include my position'}</button>
              {position && <span className="badge confirmed">Position included</span>}
            </div>
            <div className="actions">
              <button disabled={busy}>Send report</button>
            </div>
          </form>}
        {status && <p className="notice" role="status">{status}</p>}
        <p className="small muted" style={{ marginBottom: 0 }}><a href="/">Back to website</a></p>
      </main>
    </StandaloneShell>
  );
}
