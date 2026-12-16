import { useEffect, useState, type FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { subscribeToEvents } from './live';
import { Review } from './Review';
import { GraphReview } from './GraphReview';
import { DispatchQueue } from './DispatchQueue';
import { ResponderPage } from './ResponderPage';
import { LocationSharePage } from './LocationSharePage';
import { PublicReportPage } from './PublicReportPage';
import { FeedbackReview } from './FeedbackReview';
import { RegistryReview } from './RegistryReview';
import { AdminTools } from './AdminTools';
import { Mark } from './site/components/Icons';
import '@fontsource-variable/schibsted-grotesk';
import '@fontsource/dm-mono/400.css';
import './styles.css';

const origin = import.meta.env.DEV ? 'http://localhost:4010' : window.location.origin;
const api = createDoorstepClient(origin);

function Console() {
  const [account, setAccount] = useState<{ id: string; username: string; role: string }>();
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [token, setToken] = useState('');
  const [connection, setConnection] = useState('');
  const [dispatchRevision, setDispatchRevision] = useState(0);
  const [reviewRevision, setReviewRevision] = useState(0);
  const [graphRevision, setGraphRevision] = useState(0);
  const [feedbackRevision, setFeedbackRevision] = useState(0);
  const [panel, setPanel] = useState<'review' | 'graph' | 'feedback' | 'registry' | 'admin'>('review');

  useEffect(() => {
    if (!token || !account || account.role === 'mapper') return;
    return subscribeToEvents(origin, token, event => {
      if (event.type.startsWith('graph.')) setGraphRevision(value => value + 1);
      if (event.type.startsWith('grievance.') || event.type.startsWith('task.')) setFeedbackRevision(value => value + 1);
      if (event.type.startsWith('review.') || event.type.startsWith('edit_review.')) setReviewRevision(value => value + 1);
      if ((event.type.startsWith('incident.') || event.type === 'system.public_address_changed')) setDispatchRevision(value => value + 1);
    }, state => {
      setConnection(state);
      if (state === 'sign-in-required') {
        setAccount(undefined);
        setToken('');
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
    <>
      <header className="console-header">
        <div className="console-header__inner">
          <a href="/" className="console-brand"><Mark /> Doorstep</a>
          <span className="console-tag">Staff console</span>
          <a href="/" className="console-home">Back to website</a>
        </div>
      </header>
      <main className={account ? 'workspace' : 'console-login'}>
        <div className="console-intro">
          <p className="console-eyebrow">{account ? 'Operations' : 'Staff access'}</p>
          <h1>Doorstep Console</h1>
          {account ? (
            <p className="console-subtitle">Signed in as {account.username} · {account.role}</p>
          ) : (
            <p className="console-subtitle">Sign in to review captures, manage the registry, or coordinate simulated dispatch.</p>
          )}
        </div>
        {account ? (
          <>
            {connection && <p className="console-connection" data-connected={connection === 'connected'} role="status">
              Live updates · {connection.replaceAll('-', ' ')}
            </p>}
            {(account.role === 'admin' || account.role === 'dispatcher') &&
              <DispatchQueue origin={origin} token={token} accountId={account.id} revision={dispatchRevision} />}
            {(account.role === 'reviewer' || account.role === 'admin') &&
              <>
                <nav className="console-tabs" aria-label="Reviewer tools">
                  <button aria-pressed={panel === 'review'} onClick={() => setPanel('review')}>Review captures</button>
                  <button aria-pressed={panel === 'graph'} onClick={() => setPanel('graph')}>Walking graph</button>
                  <button aria-pressed={panel === 'feedback'} onClick={() => setPanel('feedback')}>Field feedback</button>
                  <button aria-pressed={panel === 'registry'} onClick={() => setPanel('registry')}>Registry</button>
                  {account.role === 'admin' && <button aria-pressed={panel === 'admin'} onClick={() => setPanel('admin')}>Administration</button>}
                </nav>
                {panel === 'review' ? <Review origin={origin} token={token} revision={reviewRevision} /> :
                  panel === 'graph' ? <GraphReview origin={origin} token={token} revision={graphRevision} /> :
                    panel === 'registry' ? <RegistryReview origin={origin} token={token} revision={reviewRevision} /> :
                      panel === 'admin' && account.role === 'admin' ? <AdminTools origin={origin} token={token} /> :
                        <FeedbackReview origin={origin} token={token} revision={feedbackRevision} />}
              </>}
          </>
        ) : (
          <form className="console-login__form" onSubmit={event => void signIn(event)}>
            <label>Username<input name="username" autoComplete="username" required /></label>
            <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
            <button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
          </form>
        )}
        {status && <p className="console-message" role="status">{status}</p>}
        {!account && <p className="console-login__footer"><a href="/report">Report a location problem</a></p>}
      </main>
    </>
  );
}

const responder = /^\/responder\/([a-f0-9]{64})\/?$/.exec(window.location.pathname);
const locationShare = /^\/location-share\/([a-f0-9]{64})\/?$/.exec(window.location.pathname);
createRoot(document.getElementById('root')!).render(responder ? <ResponderPage origin={origin} token={responder[1]} /> :
  locationShare ? <LocationSharePage origin={origin} token={locationShare[1]} /> :
  /^\/report\/?$/.test(window.location.pathname) ? <PublicReportPage origin={origin} /> : <Console />);
