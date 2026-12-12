import { useEffect, useState } from 'react';
import { toDataURL } from 'qrcode';

export function QrCode({ value, label }: { value: string; label: string }) {
  const [source, setSource] = useState<{ value: string; url: string }>();
  useEffect(() => {
    let active = true;
    toDataURL(value, { margin: 4, width: 160 }).then(url => {
      if (active) setSource({ value, url });
    }).catch(() => {
      if (active) setSource(undefined);
    });
    return () => { active = false; };
  }, [value]);
  return source?.value === value ? <img alt={label} src={source.url} width={160} height={160} /> : null;
}