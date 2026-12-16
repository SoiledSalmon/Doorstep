import { useId } from 'react';
import { inspect, pretty } from '../lib/code';
import { Check, Warn } from './Icons';

export function CodePlate({ value, onChange, samples, selected }: { value: string; onChange: (v: string) => void; samples?: string[]; selected?: string }) {
  const id = useId(); const { state } = inspect(value);
  const hint = state === 'empty' ? 'Type a code, or tap a sample.' : state === 'partial' ? `${7 - value.replace(/[\s-]/g, '').length} more characters` :
    state === 'checksum' ? 'The last character does not match. Re-read it before sending anyone.' : state === 'format' ? 'This code has a character it can never contain.' : 'Check character matches.';
  return (
    <div className="plate" data-state={state}>
      <label htmlFor={id} className="sr">Structure code</label>
      <div className="plate__row">
        <span className="plate__tag">Code</span>
        <input id={id} className="plate__input" value={value} inputMode="text" autoCapitalize="characters" autoComplete="off" spellCheck={false} placeholder="DS-0000-0" maxLength={12}
          onChange={e => onChange(pretty(e.target.value))} aria-describedby={`${id}h`} />
        <span className="plate__status">{state === 'ok' ? <Check /> : state === 'checksum' || state === 'format' ? <Warn /> : null}</span>
      </div>
      <div className="plate__hint" id={`${id}h`} aria-live="polite">
        <span>{hint}</span>
        {samples && state !== 'ok' && samples.map(s => <button key={s} className="chip" aria-pressed={selected === s} onClick={() => onChange(s)}>{s}</button>)}
      </div>
    </div>
  );
}
