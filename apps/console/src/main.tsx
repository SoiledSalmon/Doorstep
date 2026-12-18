import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { subscribeToEvents } from './live';
import { ResponderPage } from './ResponderPage';
import { LocationSharePage } from './LocationSharePage';
import { PublicReportPage } from './PublicReportPage';
import { RequestPage } from './RequestPage';
import { ResponderLanding } from './ResponderLanding';
import { SettlementView } from './views/SettlementView';
import { DispatchView } from './views/DispatchView';
import { VerificationView } from './views/VerificationView';
import { StructureDetailPage } from './views/StructureDetailPage';
import { FieldCaptureView } from './views/FieldCaptureView';
import { WalkRouteView } from './views/WalkRouteView';
import { GraphReview } from './GraphReview';
import { Mark } from './site/components/Icons';
import { DarkBackdrop, StandaloneShell } from './Shell';
import '@fontsource-variable/schibsted-grotesk';
import '@fontsource/dm-mono/400.css';
import './styles.css';

const origin = import.meta.env.DEV ? 'http://localhost:4010' : window.location.origin;
const api = createDoorstepClient(origin);

type Account = { id: string; username: string; role: string };
type Tab = 'settlement' | 'dispatch' | 'verification' | 'capture' | 'walk' | 'routes';

const TABS: { id: Tab; label: string }[] = [
  { id: 'settlement', label: 'Settlement' },
  { id: 'dispatch', label: 'Dispatch' },
  { id: 'verification', label: 'Verification' },
  { id: 'capture', label: 'Capture' },
  { id: 'walk', label: 'Record a walk' },
  { id: 'routes', label: 'Build routes' },
];

function tabsFor(role: string) {
  if (role === 'mapper') return TABS.filter(item => item.id === 'capture' || item.id === 'walk');
  if (role === 'dispatcher') return TABS.filter(item => item.id !== 'capture' && item.id !== 'walk' && item.id !== 'routes');
  return TABS;
}

function Console() {
  const [account, setAccount] = useState<Account>();
  const [token, setToken] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [connection, setConnection] = useState('');
  const [tab, setTab] = useState<Tab>('settlement');
  const [revision, setRevision] = useState(0);
  const [counts, setCounts] = useState<{ pending: number; open: number; tasks: number }>({ pending: 0, open: 0, tasks: 0 });
  const [path, setPath] = useState(window.location.pathname);

  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const navigate = (next: string) => {
    window.history.pushState({}, '', next);
    setPath(next);
  };
  const detailMatch = /^\/console\/structures\/([0-9a-fA-F-]{36})\/?$/.exec(path);

  const headers = useMemo(() => ({ Authorization: 'Bearer ' + token }), [token]);

  useEffect(() => {
    if (!token || !account || account.role === 'mapper') return;
    return subscribeToEvents(origin, token, event => {
      if (event.type.startsWith('graph.') || event.type.startsWith('review.') ||
          event.type.startsWith('incident.') || event.type.startsWith('grievance.') ||
          event.type.startsWith('task.')) {
        setRevision(value => value + 1);
      }
    }, state => {
      setConnection(state);
      if (state === 'sign-in-required') {
        setAccount(undefined);
        setToken('');
        setStatus('Please sign in again to resume live updates.');
      }
    });
  }, [token, account]);

  useEffect(() => {
    if (!token || !account || account.role === 'mapper') return;
    const controller = new AbortController();
    const signal = controller.signal;
    api.GET('/zones', { headers, signal })
      .then(async ({ data: list }) => {
        if (signal.aborted || !list?.length) return;
        const [structures, incidents, tasks] = await Promise.all([
          api.GET('/structures', { headers, signal, params: { query: {
            zoneId: list[0].id, status: 'pending_review,candidate' as never, limit: 200 } } }),
          api.GET('/incidents', { headers, signal, params: { query: { limit: 30 } } }),
          api.GET('/tasks', { headers, signal, params: { query: { status: 'open,assigned' as never, limit: 40 } } }),
        ]);
        if (signal.aborted) return;
        setCounts({
          pending: structures.data?.data.length ?? 0,
          open: (incidents.data?.data ?? []).filter(i => !['closed', 'cancelled'].includes(i.status)).length,
          tasks: tasks.data?.data.length ?? 0,
        });
      })
      .catch(() => { /* counts are a nicety */ });
    return () => controller.abort();
  }, [token, account, revision, headers]);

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
        setAccount(data.account);
        setToken(data.accessToken);
        setTab(data.account.role === 'mapper' ? 'capture' : 'settlement');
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

  if (!account) {
    return (
      <StandaloneShell tag="Operations" activeHref="/console">
        <div className="login-wrap" style={{ width: '100%' }}>
          <div className="login-card">
            <span className="eyebrow">Staff workspace</span>
            <h1>Operations sign-in</h1>
            <p className="muted" style={{ marginBottom: '.6rem' }}>
              Settlement registry, dispatch and the verification loop in one place.
            </p>
            <form onSubmit={event => void signIn(event)}>
              <label>Username
                <input name="username" autoComplete="username" required />
              </label>
              <label>Password
                <input name="password" type="password" autoComplete="current-password" required />
              </label>
              <button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
            </form>
            {status && <p className="notice bad" role="status">{status}</p>}
            <p className="small muted" style={{ marginBottom: 0 }}>
              <a href="/report">Report a location problem</a> · <a href="/request">Request help</a> · <a href="/">Back to website</a>
            </p>
          </div>
        </div>
      </StandaloneShell>
    );
  }

  return (
    <div className="app">
      <DarkBackdrop />
      <header className="app-header">
        <a href="/" className="brand"><Mark /> Doorstep</a>
        <span className="brand-tag">Operations</span>
        <span className="header-spacer" />
        {account.role !== 'mapper' && (
          <span className="live" data-on={connection === 'connected'}>
            {connection === 'connected' ? 'Live' : connection ? connection.replaceAll('-', ' ') : 'Connecting'}
          </span>
        )}
        <span className="who">Signed in as <b>{account.username}</b> · {account.role}</span>
        <a href="/" className="btn ghost sm">Website</a>
        <button className="ghost sm" onClick={() => { setAccount(undefined); setToken(''); }}>Sign out</button>
      </header>

      {!detailMatch && <nav className="tabs" role="tablist" aria-label="Operations sections">
        {tabsFor(account.role).map(item => {
          const count = item.id === 'settlement' ? counts.pending
            : item.id === 'dispatch' ? counts.open
            : item.id === 'verification' ? counts.tasks : 0;
          return (
            <button key={item.id} role="tab" className="tab" aria-selected={tab === item.id}
              onClick={() => setTab(item.id)}>
              {item.label}
              {count > 0 && <span className="count">{count}</span>}
            </button>
          );
        })}
      </nav>}

      <main className="app-main">
        {status && <p className="notice bad" role="status" style={{ marginBottom: '1rem' }}>{status}</p>}
        {detailMatch ? (
          <StructureDetailPage origin={origin} token={token} structureId={detailMatch[1]}
            onBack={() => navigate('/console')} onChanged={() => setRevision(v => v + 1)} />
        ) : <>
          {tab === 'settlement' && (
            <SettlementView origin={origin} token={token}
              onOpenStructure={id => navigate(`/console/structures/${id}`)}
              onChanged={() => setRevision(v => v + 1)} />
          )}
          {tab === 'dispatch' && (
            <DispatchView origin={origin} token={token} accountId={account.id}
              revision={revision} onChanged={() => setRevision(v => v + 1)} />
          )}
          {tab === 'verification' && (
            <VerificationView origin={origin} token={token} revision={revision}
              onOpenStructure={id => navigate(`/console/structures/${id}`)} />
          )}
          {tab === 'capture' && (
            <FieldCaptureView origin={origin} token={token} accountId={account.id}
              onChanged={() => setRevision(v => v + 1)} />
          )}
          {tab === 'walk' && (
            <WalkRouteView origin={origin} token={token} accountId={account.id} />
          )}
          {tab === 'routes' && (
            <GraphReview origin={origin} token={token} revision={revision} />
          )}
        </>}
      </main>
    </div>
  );
}

const responder = /^\/responder\/([A-Za-z0-9]{6,64})\/?$/.exec(window.location.pathname);
const locationShare = /^\/location-share\/([a-f0-9]{64})\/?$/.exec(window.location.pathname);
createRoot(document.getElementById('root')!).render(
  responder ? <ResponderPage origin={origin} token={responder[1]} /> :
  /^\/responder\/?$/.test(window.location.pathname) ? <ResponderLanding /> :
  locationShare ? <LocationSharePage origin={origin} token={locationShare[1]} /> :
  /^\/report\/?$/.test(window.location.pathname) ? <PublicReportPage origin={origin} /> :
  /^\/request\/?$/.test(window.location.pathname) ? <RequestPage origin={origin} /> :
  <Console />,
);
