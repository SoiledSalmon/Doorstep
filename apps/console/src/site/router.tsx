import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode, type MouseEvent } from 'react';

export const ROUTES: Record<string, string> = { '/': 'Doorstep', '/how': 'How it works', '/try': 'Try a code', '/privacy': 'Privacy', '/pilot': 'The pilot' };
interface Ctx { path: string; go: (to: string) => void; phase: 'idle' | 'in' | 'out'; label: string }
const C = createContext<Ctx>({ path: '/', go: () => {}, phase: 'idle', label: '' });
export const useRouter = () => useContext(C);
const clean = (p: string) => (ROUTES[p] ? p : '/');

export function RouterProvider({ children }: { children: ReactNode }) {
  const [path, setPath] = useState(() => clean(location.pathname));
  const [phase, setPhase] = useState<'idle' | 'in' | 'out'>('idle');
  const [label, setLabel] = useState('');
  const busy = useRef(false);

  const swap = useCallback((to: string, push: boolean) => {
    if (push) history.pushState({}, '', to);
    setPath(to); window.scrollTo(0, 0); document.title = to === '/' ? 'Doorstep' : `${ROUTES[to]} · Doorstep`;
  }, []);

  const go = useCallback((raw: string) => {
    const to = clean(raw);
    if (busy.current || to === path) { window.scrollTo({ top: 0, behavior: 'smooth' }); return; }
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { swap(to, true); return; }
    busy.current = true; setLabel(ROUTES[to]); setPhase('in');
    setTimeout(() => { swap(to, true); setPhase('out'); }, 760);
    setTimeout(() => { setPhase('idle'); busy.current = false; }, 1400);
  }, [path, swap]);

  useEffect(() => { const f = () => swap(clean(location.pathname), false); addEventListener('popstate', f); return () => removeEventListener('popstate', f); }, [swap]);
  return <C.Provider value={{ path, go, phase, label }}>{children}</C.Provider>;
}

export function Link({ to, className, children, onClick, ...rest }: { to: string; className?: string; children: ReactNode; onClick?: () => void } & Record<string, unknown>) {
  const { go, path } = useRouter();
  const h = (e: MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault(); onClick?.(); go(to);
  };
  return <a href={to} className={className} onClick={h} aria-current={path === to ? 'page' : undefined} {...rest}>{children}</a>;
}
