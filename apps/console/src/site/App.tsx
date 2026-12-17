import { RouterProvider, useRouter } from './router';
import { Nav, Footer, Curtain } from './components/Chrome';
import { PathField } from './components/PathField';
import Home from './pages/Home';
import How from './pages/How';
import Try from './pages/Try';
import Privacy from './pages/Privacy';
import Pilot from './pages/Pilot';
import { useEffect } from 'react';

function Page() {
  const { path } = useRouter();
  useEffect(() => {
    const els = document.querySelectorAll('[data-reveal]:not(.is-in)'); // hero items reveal on mount
    const t = setTimeout(() => document.querySelectorAll('.hero [data-reveal]').forEach(e => e.classList.add('is-in')), 80);
    void els; return () => clearTimeout(t);
  }, [path]);
  const P = { '/': Home, '/how': How, '/try': Try, '/privacy': Privacy, '/pilot': Pilot }[path] ?? Home;
  return <main key={path + location.search}><P /></main>;
}
export default function App() {
  return (<RouterProvider><div className="bg" /><PathField /><Nav /><Page /><Footer /><Curtain /></RouterProvider>);
}
