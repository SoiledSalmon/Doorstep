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
  const [panel, setPanel] = useState('review');
  const [visited, setVisited] = useState<string[]>([]);
  const [alertIncident, setAlertIncident] = useState(false);

  const selectPanel = (next: string) => {
    setPanel(next);
    setVisited(current => current.includes(next) ? current : [...current, next]);
    if (next === 'dispatch') setAlertIncident(false);
  };

  function clearSession() {
    setAccount(undefined);
    setToken('');
    setConnection('');
    setVisited([]);
    setAlertIncident(false);
  }

  useEffect(() => {
    if (!token || !account || account.role === 'mapper') return;
    return subscribeToEvents(origin, token, event => {
      if (event.type.startsWith('graph.')) setGraphRevision(value => value + 1);
      if (event.type.startsWith('grievance.') || event.type.startsWith('task.')) setFeedbackRevision(value => value + 1);
      if (event.type.startsWith('review.') || event.type.startsWith('edit_review.')) setReviewRevision(value => value + 1);
      if (event.type.startsWith('incident.') || event.type === 'system.public_address_changed') {
        setDispatchRevision(value => value + 1);
        if (account.role === 'admin' && ['incident.created', 'incident.escalated'].includes(event.type)) setAlertIncident(true);
      }
    }, state => {
      setConnection(state);
      if (state === 'sign-in-required') {
        clearSession();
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
        if (data.account.role === 'mapper') {
          setStatus('Mapper accounts sign in through the Doorstep Android app.');
          return;
        }
        selectPanel(data.account.role === 'reviewer' ? 'review' : 'dispatch');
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
          <a href="/" className="console-home">Back to website</a>
          {account && <>
            <span className="staff-account">{account.username} · {account.role}</span>
            <span className="console-connection" data-connected={connection === 'connected'} role="status">
              Live updates · {(connection || 'connecting').replaceAll('-', ' ')}
            </span>
            <button className="staff-secondary" onClick={() => { clearSession(); setStatus('Signed out.'); }}>Sign out</button>
          </>}
        </div>
      </header>
      <main className={account ? 'workspace staff-workspace' : 'console-login'}>
        {account ? (() => {
          const reviewer = account.role !== 'dispatcher';
          const admin = account.role === 'admin';
          const workspaces = [
            ...(!reviewer || admin ? [{ id: 'dispatch', title: 'Dispatch', view: <DispatchQueue origin={origin} token={token} accountId={account.id} revision={dispatchRevision} /> }] : []),
            ...(reviewer ? [
              { id: 'review', title: 'Review captures', view: <Review origin={origin} token={token} revision={reviewRevision} /> },
              { id: 'graph', title: 'Walking graph', view: <GraphReview origin={origin} token={token} revision={graphRevision} /> },
              { id: 'feedback', title: 'Field feedback', view: <FeedbackReview origin={origin} token={token} revision={feedbackRevision} /> },
              { id: 'registry', title: 'Registry', view: <RegistryReview origin={origin} token={token} revision={reviewRevision} /> },
            ] : []),
            ...(admin ? [{ id: 'admin', title: 'Administration', view: <AdminTools origin={origin} token={token} /> }] : []),
          ];
          return <>
            <aside className="staff-sidebar">
              <h1>Staff console</h1>
              {workspaces.length > 1 && <label className="staff-workspace-picker">Workspace
                <select value={panel} onChange={event => selectPanel(event.target.value)}>
                  {workspaces.map(({ id, title }) => <option key={id} value={id}>{title}</option>)}
                </select>
              </label>}
              <nav aria-label="Staff workspaces">
                {workspaces.map(({ id, title }) => <button key={id} aria-current={panel === id ? 'page' : undefined}
                  onClick={() => selectPanel(id)}>{title}</button>)}
              </nav>
              {alertIncident && panel !== 'dispatch' && <button className="staff-alert" onClick={() => selectPanel('dispatch')}>Check new incident activity</button>}
            </aside>
            <div className="staff-content">
              {workspaces.filter(item => visited.includes(item.id)).map(item =>
                <div key={item.id} hidden={panel !== item.id}>{item.view}</div>)}
            </div>
          </>;
        })() : (
          <>
          <div className="console-intro">
            <h1>Staff console</h1>
            <p className="console-subtitle">Review captures, manage the registry, or coordinate simulated dispatch.</p>
          </div>
          <form className="console-login__form" onSubmit={event => void signIn(event)}>
            <label>Username<input name="username" autoComplete="username" required /></label>
            <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
            <button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
          </form>
          <p>Mapping or linking a residence? Open the Doorstep Android app and choose Mapper or Resident.</p>
          </>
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
  /^\/report\/?$/.test(window.location.pathname) ? <PublicReportPage origin={origin} /> :
  /^\/console\/?$/.test(window.location.pathname) ? <Console /> :
  <main><h1>Invalid Doorstep link</h1><p>Ask the person who sent it for a fresh link.</p><a href="/">Back to Doorstep</a></main>);
