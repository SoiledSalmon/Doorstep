import { useState } from 'react';
import { StandaloneShell } from './Shell';

export function ResponderLanding() {
  const [link, setLink] = useState('');
  const [error, setError] = useState('');

  function open(event: React.FormEvent) {
    event.preventDefault();
    const text = link.trim();
    const fromUrl = /\/([A-Za-z0-9]{6,64})\/?$/.exec(text);
    const bare = /^[A-Za-z0-9]{6,64}$/.exec(text);
    const code = fromUrl?.[1] ?? bare?.[0];
    if (!code) { setError('Paste the whole link your dispatcher sent, or just the job code.'); return; }
    window.location.href = '/responder/' + code;
  }

  return (
    <StandaloneShell tag="Responder" activeHref="/responder">
      <main className="public-page">
        <span className="eyebrow">Field dispatch handoff</span>
        <h1>Responder</h1>
        <p className="muted">Each job has its own private link, sent to you by the dispatch desk. Open that link to see the building, the door photo and the walking directions.</p>
        <form onSubmit={open}>
          <label>Your job link or code
            <input value={link} onChange={event => { setLink(event.target.value); setError(''); }}
              placeholder="https://…/responder/… or X26MVV" autoComplete="off" />
          </label>
          <div className="actions">
            <button type="submit">Open job</button>
          </div>
          {error && <p className="notice bad" role="status">{error}</p>}
        </form>
        <p className="small muted" style={{ marginBottom: 0 }}>Links expire, and can be cancelled by the dispatcher at any time. <a href="/">Back to website</a></p>
      </main>
    </StandaloneShell>
  );
}
