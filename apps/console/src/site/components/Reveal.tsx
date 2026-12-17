import { createElement, useEffect, useRef, useState, type ReactNode, type CSSProperties } from 'react';

export function useInView<T extends Element>(threshold = 0.2) {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const el = ref.current; if (!el) return;
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setSeen(true); io.disconnect(); } }, { threshold, rootMargin: '0px 0px -6% 0px' });
    io.observe(el); return () => io.disconnect();
  }, [threshold]);
  return [ref, seen] as const;
}

export function Reveal({ as = 'div', i = 0, className = '', children, style }: { as?: string; i?: number; className?: string; children: ReactNode; style?: CSSProperties }) {
  const [ref, seen] = useInView<HTMLElement>(0.12);
  return createElement(as, { ref, 'data-reveal': '', className: `${className} ${seen ? 'is-in' : ''}`, style: { '--i': i, ...style } }, children);
}

export function CountUp({ to, ms = 1400 }: { to: number; ms?: number }) {
  const [ref, seen] = useInView<HTMLElement>(0.5);
  const [v, setV] = useState(0);
  useEffect(() => {
    if (!seen) return;
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { setV(to); return; }
    let raf = 0; const t0 = performance.now();
    const tick = (t: number) => { const p = Math.min(1, (t - t0) / ms); setV(Math.round(to * (1 - Math.pow(1 - p, 4)))); if (p < 1) raf = requestAnimationFrame(tick); };
    raf = requestAnimationFrame(tick); return () => cancelAnimationFrame(raf);
  }, [seen, to, ms]);
  return <b ref={ref as never} className="num">{v}</b>;
}
