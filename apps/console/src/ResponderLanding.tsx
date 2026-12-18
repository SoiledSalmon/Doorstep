import { useState } from 'react';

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
    <main className="public-page">
      <h1>Responder</h1>
      <p>Each job has its own private link, sent to you by the dispatch desk. Open that link to see the building, the door photo and the walking directions.</p>
      <form onSubmit={open}>
        <label>Your job link
          <input value={link} onChange={event => { setLink(event.target.value); setError(''); }}
            placeholder="https://…/responder/…" autoComplete="off" />
        </label>
        <div className="actions">
          <button type="submit">Open job</button>
        </div>
        {error && <p className="small" role="status">{error}</p>}
      </form>
      <p className="small muted">Links expire, and can be cancelled by the dispatcher at any time.</p>
    </main>
  );
}
