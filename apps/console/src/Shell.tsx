import type { ReactNode } from 'react';
import { Mark } from './site/components/Icons';

const SURFACE_LINKS = [
  { href: '/', label: 'Website' },
  { href: '/console', label: 'Console' },
  { href: '/request', label: 'Request' },
  { href: '/responder', label: 'Responder' },
  { href: '/report', label: 'Report' },
] as const;

export function DarkBackdrop() {
  return <div className="console-bg" aria-hidden="true" />;
}

export function StandaloneShell({ tag, activeHref, children }: {
  tag: string;
  activeHref?: string;
  children: ReactNode;
}) {
  return (
    <div className="app">
      <DarkBackdrop />
      <header className="app-header">
        <a href="/" className="brand"><Mark /> Doorstep</a>
        <span className="brand-tag">{tag}</span>
        <span className="header-spacer" />
        <nav className="header-nav" aria-label="Doorstep surfaces">
          {SURFACE_LINKS.map(item => (
            <a key={item.href} href={item.href}
              className="header-link"
              aria-current={activeHref === item.href ? 'page' : undefined}>
              {item.label}
            </a>
          ))}
        </nav>
      </header>
      <div className="standalone-wrap">
        {children}
      </div>
    </div>
  );
}

