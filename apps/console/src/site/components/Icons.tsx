import type { ReactNode } from 'react';
const P = (d: ReactNode) => (p: { className?: string }) => (
  <svg viewBox="0 0 24 24" className={`ico ${p.className ?? ''}`} aria-hidden="true">{d}</svg>
);
export const Arrow = P(<path d="M5 12h14M13 6l6 6-6 6" />);
export const ArrowUR = P(<path d="M7 17 17 7M8 7h9v9" />);
export const Check = P(<path d="m5 12.5 4.5 4.5L19 7.5" />);
export const Cross = P(<path d="M6 6l12 12M18 6 6 18" />);
export const Caret = P(<path d="m9 6 6 6-6 6" />);
export const Dot = P(<circle cx="12" cy="12" r="3" />);
export const Warn = P(<><path d="M12 4 3 19h18L12 4Z" /><path d="M12 10v4M12 16.8v.2" /></>);
export const Mark = ({ className = '' }: { className?: string }) => (
  <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
    <rect width="32" height="32" rx="9" fill="#3C4044" />
    <path d="M10 24V14.5a6 6 0 0 1 12 0V24Z" fill="none" stroke="#FBF9F6" strokeWidth="2" strokeLinejoin="round" />
    <circle className="brand__dot" cx="19" cy="19.5" r="1.7" fill="#FD7B41" />
  </svg>
);
