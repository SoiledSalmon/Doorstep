import { useEffect, useState, type FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { subscribeToEvents } from './live';
import { Review } from './Review';
import { GraphReview } from './GraphReview';
import './styles.css';

const origin = import.meta.env.DEV ? 'http://localhost:4010' : window.location.origin;
const api = createDoorstepClient(origin);

function Console() {
  const [account, setAccount] = useState<{ username: string; role: string }>();
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [token, setToken] = useState('');
  const [connection, setConnection] = useState('');
  const [lastIncident, setLastIncident] = useState<string>();
  const [reviewRevision, setReviewRevision] = useState(0);
  const [graphRevision, setGraphRevision] = useState(0);
  const [panel, setPanel] = useState<'review' | 'graph'>('review');

  useEffect(() => {
    if (!token || !account || account.role === 'mapper') return;
    return subscribeToEvents(origin, token, event => {
      if (event.type.startsWith('graph.')) setGraphRevision(value => value + 1);
      if (event.type.startsWith('review.')) setReviewRevision(value => value + 1);
      if (event.type === 'incident.created' && event.data.incidentId) {
        setLastIncident(event.data.incidentId);
      }
    }, state => {
      setConnection(state);
      if (state === 'sign-in-required') {
        setAccount(undefined);
        setToken('');
        setLastIncident(undefined);
        setStatus('Sign in again to resume live updates.');
      }
    });
  }, [token, account]);


  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    setBusy(true);
    setStatus('');
    try {
      const { data, error } = await api.POST('/auth/login', {
        body: { username: String(fields.get('username')).trim(), password: String(fields.get('password')) },
      });
      if (data) {
        if (data.account.role === 'mapper' && !import.meta.env.DEV) {
          setStatus(messageForError('FORBIDDEN_ROLE'));
          return;
        }
        setAccount(data.account);
        setToken(data.accessToken);
      } else {
        setStatus(messageForError(error?.error?.code));
      }
    } catch {
      setStatus('Cannot reach the Doorstep server.');
    } finally {
      form.reset();
      setBusy(false);
    }
  }

  return (
    <main className={account ? 'workspace' : undefined}>
      <h1>Doorstep Console</h1>
      {account ? (
        <>
          <p>Signed in as {account.username} · {account.role}</p>
          {connection && <p role="status">Live updates · {connection.replaceAll('-', ' ')}</p>}
          {lastIncident && account.role !== 'reviewer' && <p>Latest incident {lastIncident}</p>}
          {(account.role === 'reviewer' || account.role === 'admin') &&
            <>
              <nav aria-label="Reviewer tools">
                <button aria-pressed={panel === 'review'} onClick={() => setPanel('review')}>Review captures</button>
                <button aria-pressed={panel === 'graph'} onClick={() => setPanel('graph')}>Walking graph</button>
              </nav>
              {panel === 'review' ? <Review origin={origin} token={token} revision={reviewRevision} /> :
                <GraphReview origin={origin} token={token} revision={graphRevision} />}
            </>}
        </>
      ) : (
        <form onSubmit={event => void signIn(event)}>
          <label>Username<input name="username" autoComplete="username" required /></label>
          <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
          <button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        </form>
      )}
      {status && <p role="status">{status}</p>}
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<Console />);
