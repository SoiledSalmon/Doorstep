import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useRouter, ROUTES } from '../router';
import { Arrow, ArrowUR, Mark } from './Icons';
import { site, SURFACES } from '../site.config';

const links = [['/how', 'How it works'], ['/try', 'Try a code'], ['/privacy', 'Privacy'], ['/pilot', 'The pilot']] as const;

export function Nav() {
  const { path } = useRouter();
  const [solid, setSolid] = useState(false), [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null), pill = useRef<HTMLSpanElement>(null);
  useEffect(() => { const f = () => setSolid(scrollY > 12); f(); addEventListener('scroll', f, { passive: true }); return () => removeEventListener('scroll', f); }, []);
  useEffect(() => setOpen(false), [path]);
  useLayoutEffect(() => {
    const a = wrap.current?.querySelector<HTMLElement>('a[aria-current="page"]'), p = pill.current; if (!p) return;
    if (!a) { p.style.opacity = '0'; return; }
    p.style.opacity = '1'; p.style.width = `${a.offsetWidth}px`; p.style.transform = `translateX(${a.offsetLeft}px)`;
  }, [path]);
  return (<>
    <header className="nav" data-solid={solid || open}>
      <div className="nav__in">
        <Link to="/" className="brand"><Mark />Doorstep</Link>
        <nav className="nav__links" ref={wrap} aria-label="Main"><span className="nav__pill" ref={pill} />{links.map(([to, l]) => <Link key={to} to={to}>{l}</Link>)}</nav>
        <div className="nav__cta">
          <a className="btn btn--sm" href="/console">Console <Arrow /></a>
          <a className="btn btn--sm btn--ghost" href={site.repo} target="_blank" rel="noreferrer">Source <ArrowUR /></a>
          <button className="burger" aria-expanded={open} aria-label="Menu" onClick={() => setOpen(o => !o)}><i /><i /></button>
        </div>
      </div>
    </header>
    <div className="sheet" data-open={open}>
      {[['/', 'Home'], ...links].map(([to, l], i) => <Link key={to} to={to} style={{ '--i': i }}>{l}</Link>)}
      <div className="sheet__apps">
        <span className="eyebrow">Live sites</span>
        <div className="sheet__appgrid">
          {SURFACES.map(s => (
            <a key={s.href} href={s.href}>
              <b>{s.title}</b>
              <span className="mono">{s.href}</span>
            </a>
          ))}
        </div>
      </div>
    </div>
  </>);
}

export function Footer() {
  return (
    <footer className="footer">
      <div className="wrap">
        <div className="footer__grid">
          <div style={{ display: 'grid', gap: 16, alignContent: 'start' }}>
            <Link to="/" className="brand"><Mark />Doorstep</Link>
            <p className="muted">An offline-first address registry and simulated emergency dispatch, for places without street addresses.</p>
          </div>
          <div><h4>Explore</h4><ul>{Object.entries(ROUTES).filter(([p]) => p !== '/').map(([p, l]) => <li key={p}><Link to={p}>{l}</Link></li>)}</ul></div>
          <div><h4>Live sites</h4><ul>{SURFACES.map(s => <li key={s.href}><a href={s.href}>{s.title}</a></li>)}</ul></div>
          <div><h4>Project</h4><ul>
            <li><a href={site.repo} target="_blank" rel="noreferrer">Source code</a></li>
            <li><a href={site.docs.design} target="_blank" rel="noreferrer">Product design</a></li>
            <li><a href={site.docs.architecture} target="_blank" rel="noreferrer">Architecture</a></li>
            <li><a href={site.docs.api} target="_blank" rel="noreferrer">API contract</a></li></ul></div>
          <div><h4>Status</h4><p className="muted" style={{ fontSize: 'var(--t-sm)' }}>Pilot in progress. Boundary and routing data are drafts. Every demo here is simulated.</p>
            {site.team.length > 0 && <ul style={{ marginTop: 16 }}>{site.team.map(t => <li key={t.name}>{t.url ? <a href={t.url}>{t.name}</a> : t.name} <span className="muted">· {t.role}</span></li>)}</ul>}</div>
        </div>
        <div className="footer__word" aria-hidden="true">Doorstep</div>
        <div className="footer__fine"><span>Doorstep never calls or texts a real emergency number.</span><span>Maps on this site are illustrative. Campus data, where shown, © OpenStreetMap contributors.</span></div>
      </div>
    </footer>
  );
}

export function Curtain() {
  const { phase, label } = useRouter();
  return <div className="curtain" data-phase={phase} aria-hidden="true"><div className="curtain__a" /><div className="curtain__b"><span className="curtain__label">{label}</span></div></div>;
}
export const Btn = ({ to, children, ghost, light, onClick }: { to?: string; children: React.ReactNode; ghost?: boolean; light?: boolean; onClick?: () => void }) => {
  const cls = `btn ${ghost ? 'btn--ghost' : ''} ${light ? 'btn--light' : ''}`;
  return to ? <Link to={to} className={cls}>{children}<Arrow /></Link> : <button className={cls} onClick={onClick}>{children}<Arrow /></button>;
};
