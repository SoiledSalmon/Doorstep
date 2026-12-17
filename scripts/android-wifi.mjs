import { spawn } from 'node:child_process';
import { createServer, connect } from 'node:net';

const [host, consolePort, metroPort, expo] = process.argv.slice(2);
const connections = new Set();
const proxy = createServer(client => {
  const upstream = connect(Number(consolePort), '127.0.0.1');
  connections.add(client);
  client.on('close', () => { connections.delete(client); upstream.destroy(); });
  client.on('error', () => upstream.destroy());
  upstream.on('error', () => client.destroy());
  client.pipe(upstream).pipe(client);
});
await new Promise((resolve, reject) => {
  proxy.once('error', reject);
  proxy.listen(Number(consolePort), host, resolve);
});
console.log(`Connect to Doorstep: http://${host}:${consolePort}`);
console.log('Use the Metro QR in Expo Go. Use USB loopback or a trusted HTTPS origin for phone browser location and responder tests.');
const metro = spawn(process.execPath, [expo, 'start', '--go', '--lan', '--port', metroPort], {
  env: { ...process.env, REACT_NATIVE_PACKAGER_HOSTNAME: host }, stdio: 'inherit',
});
function stop() {
  for (const socket of connections) socket.destroy();
  proxy.close();
}
process.once('SIGINT', () => { metro.kill('SIGINT'); stop(); });
process.once('SIGTERM', () => { metro.kill(); stop(); });
metro.once('exit', code => { process.exitCode = code ?? 0; stop(); });
metro.once('error', error => { console.error(error.message); process.exitCode = 1; stop(); });
