// The container has no network. Only this relay opens host TCP connections.
import http from 'node:http';
import https from 'node:https';
import net from 'node:net';
import { chmodSync, lstatSync, readFileSync } from 'node:fs';

const dir = process.env.RUNTIME_DIRECTORY;
const allowed = new Set([
  'GET /v1/quota',
  'GET /provider/v1/models?view=client',
  'POST /v1/fingerprint/record',
  'POST /v1/lifecycle-events',
  'POST /v1/generate',
  'POST /v1/web-search',
]);

// Order and credit override follow command-code 1.100.0 evaluateModelAccess.
const plans = [
  'individual-go', 'individual-go-v1', 'individual-goat', 'individual-pro',
  'individual-pro-v1', 'individual-provider', 'individual-max', 'individual-ultra', 'teams-pro',
];

function quotaWindow(window) {
  if (!window) return null;
  const { used, cap, resetAt, exceeded } = window;
  return {
    used, cap, exceeded,
    usedPercent: cap > 0 ? Number((used / cap * 100).toFixed(2)) : null,
    resetAt: resetAt ? new Date(resetAt).toISOString() : null,
  };
}

async function accountData(key, quota) {
  const signal = AbortSignal.timeout(8500);
  async function get(path, authenticated = true) {
    const response = await fetch('https://api.commandcode.ai' + path, {
      signal, redirect: 'error',
      headers: authenticated ? { authorization: 'Bearer ' + key } : {},
    });
    if (!response.ok) throw new Error('Catalog lookup failed');
    return response.json();
  }
  // Billing endpoints stay host-only. Never return account data to the container.
  const identity = await get('/v1/whoami');
  if (!identity.success) throw new Error('Account lookup failed');
  const query = identity.org?.id ? '?orgId=' + encodeURIComponent(identity.org.id) : '';
  const [subscription, balance, catalog] = await Promise.all([
    get('/v1/billing/subscriptions' + query),
    get('/v1/billing/credits' + query),
    quota ? null : get('/provider/v1/models?view=client', false),
  ]);
  const { purchasedCredits, freeCredits, monthlyCredits } = balance.credits;
  if (quota) {
    const limits = balance.windowLimits;
    return {
      credits: { monthlyCredits, purchasedCredits, freeCredits },
      currentPeriodEnd: subscription.data?.currentPeriodEnd ?? null,
      fiveHour: quotaWindow(limits?.fiveHour),
      weekly: quotaWindow(limits?.weekly),
    };
  }
  const extra = purchasedCredits > 0 || freeCredits > 0;
  const active = subscription.success && ['active', 'trialing', 'past_due'].includes(subscription.data?.status);
  const rank = active && monthlyCredits > 0 ? plans.indexOf(subscription.data.planId) : -1;
  const data = catalog.data.filter(model => {
    if (model.hidden) return false;
    const required = plans.indexOf(model.minimumPlan);
    return extra || (required >= 0 && required <= rank);
  });
  return { catalogVersion: catalog.catalogVersion, data };
}

const upstream = http.createServer((req, res) => {
  if (!allowed.has(req.method + ' ' + req.url)) {
    res.writeHead(403).end();
    return;
  }
  let key;
  try {
    key = readFileSync(process.env.COMMANDCODE_KEY_FILE, 'utf8').trim();
  } catch {
    // Missing and malformed secrets produce the same error.
  }
  if (!key || !/^user_[A-Za-z0-9_-]+$/.test(key)) {
    res.writeHead(503, { 'Content-Type': 'application/json' });
    res.end('{"error":{"message":"Command Code credential unavailable"}}');
    return;
  }
  if (req.method === 'GET') {
    accountData(key, req.url === '/v1/quota').then(data => {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(data));
    }).catch(() => res.writeHead(503).end());
    return;
  }
  const headers = { ...req.headers, host: 'api.commandcode.ai', authorization: 'Bearer ' + key };
  delete headers['x-api-key'];
  delete headers['proxy-authorization'];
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
