// The container has no network. Only this relay opens host TCP connections.
import http from 'node:http';
import https from 'node:https';
import net from 'node:net';
import { chmodSync, lstatSync, readFileSync } from 'node:fs';

const dir = process.env.RUNTIME_DIRECTORY;
const allowed = new Set([
  'GET /provider/v1/models?view=client',
  'POST /v1/fingerprint/record',
  'POST /v1/lifecycle-events',
  'POST /v1/generate',
  'POST /v1/web-search',
]);

const upstream = http.createServer((req, res) => {
  if (!allowed.has(req.method + ' ' + req.url)) {
    res.writeHead(403).end();
    return;
  }
  // Never use a client-supplied authority or follow redirects.
  const headers = { ...req.headers, host: 'api.commandcode.ai' };
  // Keep discovery anonymous and ignore any credential supplied by a client.
  delete headers.authorization;
  delete headers['x-api-key'];
  delete headers['proxy-authorization'];
  if (req.method === 'POST') {
    // Read through the SOPS symlink on each request so rotations take effect.
    let key;
    try {
      key = readFileSync(process.env.COMMANDCODE_KEY_FILE, 'utf8').trim();
    } catch {
      // Use the same generic error for missing and malformed secrets.
    }
    if (!key || !/^user_[A-Za-z0-9_-]+$/.test(key)) {
      res.writeHead(503, { 'Content-Type': 'application/json' });
      res.end('{"error":{"message":"Command Code credential unavailable"}}');
      return;
    }
    headers.authorization = 'Bearer ' + key;
  }
  delete headers.connection;
  delete headers['transfer-encoding'];
  const out = https.request({
    hostname: 'api.commandcode.ai', path: req.url, method: req.method, headers,
  }, reply => {
    res.writeHead(reply.statusCode, reply.headers);
    reply.on('error', () => res.destroy());
    reply.pipe(res);
  });
  res.on('close', () => out.destroy());
  out.on('error', () => {
    if (!res.headersSent) res.writeHead(502);
    res.end();
  });
  req.pipe(out);
});
upstream.listen(dir + '/upstream.sock', () => {
  // The private parent is 0700. The rootless container uses a subordinate UID.
  chmodSync(dir + '/upstream.sock', 0o666);
});

const local = net.createServer(client => {
  const path = dir + '/inbound/api.sock';
  if (!lstatSync(path, { throwIfNoEntry: false })?.isSocket()) {
    client.destroy();
    return;
  }
  const peer = net.connect(path);
  client.on('error', () => peer.destroy());
  peer.on('error', () => client.destroy());
  client.on('close', () => peer.destroy());
  peer.on('close', () => client.destroy());
  client.pipe(peer).pipe(client);
});
local.listen(3050, '127.0.0.1');
