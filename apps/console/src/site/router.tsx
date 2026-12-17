import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode, type MouseEvent } from 'react';

export const ROUTES: Record<string, string> = { '/': 'Doorstep', '/how': 'How it works', '/try': 'Try a code', '/privacy': 'Privacy', '/pilot': 'The pilot' };
interface Ctx { path: string; go: (to: string) => void; phase: 'idle' | 'in' | 'out'; label: string }
const C = createContext<Ctx>({ path: '/', go: () => {}, phase: 'idle', label: '' });
export const useRouter = () => useContext(C);
function clean(raw: string) {
  const url = new URL(raw, window.location.origin);
  const pathname = url.pathname.replace(/\/+$/, '') || '/';
  return Object.hasOwn(ROUTES, pathname) ? pathname : '/';
}

export function RouterProvider({ children }: { children: ReactNode }) {
  const [address, setAddress] = useState(() => location.href);
  const path = clean(address);
  const [phase, setPhase] = useState<'idle' | 'in' | 'out'>('idle');
  const [label, setLabel] = useState('');
  const timers = useRef<number[]>([]);
  const cancelTransition = useCallback(() => { timers.current.forEach(clearTimeout); timers.current = []; }, []);

  const swap = useCallback((raw: string, push: boolean) => {
    const to = clean(raw);
    if (push) history.pushState({}, '', raw);
    setAddress(location.href); window.scrollTo(0, 0); document.title = to === '/' ? 'Doorstep' : `${ROUTES[to]} · Doorstep`;
  }, []);

  const go = useCallback((raw: string) => {
    cancelTransition();
    if (new URL(raw, location.origin).href === location.href) {
      setPhase('idle');
      window.scrollTo(0, 0);
      return;
    }
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { swap(raw, true); setPhase('idle'); return; }
    setLabel(ROUTES[clean(raw)]);
    setPhase('in');
    timers.current = [
      window.setTimeout(() => { swap(raw, true); setPhase('out'); }, 220),
      window.setTimeout(() => setPhase('idle'), 500),
    ];
  }, [cancelTransition, swap]);

  useEffect(() => {
    const onPop = () => { cancelTransition(); setPhase('idle'); swap(location.href, false); };
    addEventListener('popstate', onPop);
    return () => { removeEventListener('popstate', onPop); cancelTransition(); };
  }, [cancelTransition, swap]);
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
