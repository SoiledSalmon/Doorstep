export function serverOrigin(input: string): string {
  let url = new URL(input.trim());
  if (url.protocol === 'doorstep:' && url.hostname === 'server') {
    const origin = url.searchParams.get('u');
    if (!origin) throw new Error('This QR code has no server address.');
    url = new URL(origin);
  }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password ||
      !['/', '/api/v1', '/api/v1/'].includes(url.pathname) || url.search || url.hash) {
    throw new Error('Enter a Doorstep server address.');
  }
  return url.origin;
}
