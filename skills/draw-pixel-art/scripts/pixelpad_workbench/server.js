#!/usr/bin/env node
'use strict';

/*
 * PixelPad shared live workbench bridge (Node.js built-ins only).
 *
 * One bridge process per resolved PIXELPAD_MCP_ROOT, discovered through a
 * per-user temporary registry keyed by a hash of the root path. It serves the
 * static workbench page plus:
 *   GET  /events?token=<view_token>     SSE stream of the latest full state
 *   POST /event?token=<publish_token>   ingest one committed snapshot
 *   GET  /lease?token=<publish_token>   held open by each live MCP process
 *   GET  /health?token=<publish_token>  bridge liveness probe
 *
 * State is in-memory and scoped to the current set of live MCP processes.
 * When the last lease closes, the bridge clears state, removes its registry
 * and exits. Never exposes filesystem paths, directory listings, edit APIs,
 * or network interfaces other than 127.0.0.1.
 */

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawn } = require('node:child_process');

const MAX_BODY_BYTES = 4 * 1024 * 1024;
const STARTUP_TIMEOUT_MS = 2000;
const HEARTBEAT_MS = 15000;

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === '--state-dir' || token === '--key' || token === '--assets-dir') {
      out[token.slice(2).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = argv[i + 1];
      i += 1;
    }
  }
  return out;
}

function envFlagDisabled(name) {
  const raw = (process.env[name] || '').trim().toLowerCase();
  return raw === '0' || raw === 'false' || raw === 'off' || raw === 'no';
}

const args = parseArgs(process.argv);
const stateDir = args.stateDir;
const rootKey = args.key;
const assetsDir = args.assetsDir;

if (!stateDir || !rootKey || !/^[0-9a-f]{16,64}$/.test(rootKey) || !assetsDir) {
  process.exit(2);
}

let registryPath;
try {
  fs.mkdirSync(stateDir, { recursive: true });
  registryPath = path.join(stateDir, `${rootKey}.json`);
} catch (_) {
  process.exit(2);
}
const lockPath = `${registryPath}.lock`;

const autoOpen = !envFlagDisabled('PIXELPAD_WORKBENCH_OPEN');
const openerOverride = (process.env.PIXELPAD_WORKBENCH_OPENER || '').trim();

let server = null;
let port = 0;
let publishToken = '';
let viewToken = '';
let shuttingDown = false;
let hadLease = false;
let browserOpened = false;
let lockHeld = false;

const cards = [];
const cardsByKey = new Map();
let nextNumber = 1;
const sseClients = new Set();
const leases = new Set();
const sockets = new Set();
let heartbeatTimer = null;
let startupTimer = null;

const assets = new Map();
for (const [route, file, contentType] of [
  ['/', 'index.html', 'text/html; charset=utf-8'],
  ['/index.html', 'index.html', 'text/html; charset=utf-8'],
  ['/workbench.css', 'workbench.css', 'text/css; charset=utf-8'],
  ['/workbench.js', 'workbench.js', 'text/javascript; charset=utf-8'],
]) {
  try {
    assets.set(route, {
      body: fs.readFileSync(path.join(assetsDir, file)),
      contentType,
    });
  } catch (_) {
    // Missing asset only affects that route; the bridge still runs for tests.
  }
}

function acquireLock() {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const fd = fs.openSync(lockPath, 'wx', 0o600);
      fs.writeSync(fd, String(process.pid));
      fs.closeSync(fd);
      lockHeld = true;
      return true;
    } catch (error) {
      if (error.code !== 'EEXIST') return false;
      try {
        const stat = fs.statSync(lockPath);
        if (Date.now() - stat.mtimeMs > 5000) {
          fs.unlinkSync(lockPath);
          continue;
        }
      } catch (_) {
        // fall through and retry once
      }
      return false;
    }
  }
  return false;
}

function releaseLock() {
  if (!lockHeld) return;
  lockHeld = false;
  try {
    fs.unlinkSync(lockPath);
  } catch (_) {
    // already gone
  }
}

function writeRegistry() {
  const payload = {
    pid: process.pid,
    port,
    publish_token: publishToken,
    view_token: viewToken,
    key: rootKey,
    started_at: Date.now(),
  };
  const tmp = `${registryPath}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(payload), { encoding: 'utf8', mode: 0o600 });
  try {
    fs.renameSync(tmp, registryPath);
  } catch (_) {
    try {
      fs.rmSync(registryPath, { force: true });
    } catch (_) {
      // ignore
    }
    fs.renameSync(tmp, registryPath);
  }
}

function removeRegistryIfOwned() {
  try {
    const current = JSON.parse(fs.readFileSync(registryPath, 'utf8'));
    if (current && current.pid === process.pid && current.publish_token === publishToken) {
      fs.unlinkSync(registryPath);
    }
  } catch (_) {
    // missing or foreign registry: leave it alone
  }
}

function existingBridgeAlive() {
  return new Promise((resolve) => {
    let reg;
    try {
      reg = JSON.parse(fs.readFileSync(registryPath, 'utf8'));
    } catch (_) {
      resolve(false);
      return;
    }
    if (!reg || !Number.isInteger(reg.port) || reg.port < 1 || reg.port > 65535 || typeof reg.publish_token !== 'string') {
      resolve(false);
      return;
    }
    const probe = http.get(
      {
        host: '127.0.0.1',
        port: reg.port,
        path: `/health?token=${encodeURIComponent(reg.publish_token)}`,
        timeout: 400,
      },
      (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      },
    );
    probe.on('error', () => resolve(false));
    probe.on('timeout', () => {
      probe.destroy();
      resolve(false);
    });
  });
}

function tokenOk(given, expected) {
  if (typeof given !== 'string' || typeof expected !== 'string' || given.length !== expected.length) return false;
  try {
    return crypto.timingSafeEqual(Buffer.from(given, 'utf8'), Buffer.from(expected, 'utf8'));
  } catch (_) {
    return false;
  }
}

function send(res, status, body, contentType = 'text/plain; charset=utf-8') {
  if (res.writableEnded || res.destroyed) return;
  const payload = Buffer.isBuffer(body) ? body : Buffer.from(String(body), 'utf8');
  res.writeHead(status, {
    'Content-Type': contentType,
    'Content-Length': payload.length,
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
  });
  res.end(payload);
}

function deny(res) {
  send(res, 403, 'forbidden');
}

function validateSnapshot(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return null;
  const { width, height, palette, grid, rev } = snapshot;
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 || width > 128 || height > 128) {
    return null;
  }
  if (!Number.isInteger(rev) || rev < 0) return null;
  if (!Array.isArray(palette) || palette.length < 1 || palette.length > 256) return null;
  if (palette[0] !== 'transparent') return null;
  for (let i = 1; i < palette.length; i += 1) {
    if (typeof palette[i] !== 'string' || !/^#[0-9A-Fa-f]{6}$/.test(palette[i])) return null;
  }
  if (!Array.isArray(grid) || grid.length !== width * height) return null;
  for (let i = 0; i < grid.length; i += 1) {
    const value = grid[i];
    if (!Number.isInteger(value) || value < 0 || value >= palette.length) return null;
  }
  return { width, height, palette: palette.slice(), grid: grid.slice(), rev };
}

function publicState() {
  return {
    cards: cards.map((card) => ({
      number: card.number,
      width: card.snapshot.width,
      height: card.snapshot.height,
      palette: card.snapshot.palette,
      grid: card.snapshot.grid,
      rev: card.snapshot.rev,
      updatedAt: card.updatedAt,
    })),
  };
}

function stateFrame() {
  return `event: state\ndata: ${JSON.stringify(publicState())}\n\n`;
}

function broadcastState() {
  if (sseClients.size === 0) return;
  const frame = stateFrame();
  for (const client of sseClients) {
    try {
      client.write(frame);
    } catch (_) {
      // closed clients are removed by their own close handlers
    }
  }
}

function openBrowser() {
  if (!autoOpen || browserOpened) return;
  browserOpened = true;
  const url = `http://127.0.0.1:${port}/#t=${viewToken}`;
  let command = 'xdg-open';
  let commandArgs = [url];
  if (openerOverride) {
    if (/\.(?:mjs|cjs|js)$/i.test(openerOverride)) {
      command = process.execPath;
      commandArgs = [openerOverride, url];
    } else {
      command = openerOverride;
      commandArgs = [url];
    }
  } else if (process.platform === 'win32') {
    command = 'rundll32.exe';
    commandArgs = ['url.dll,FileProtocolHandler', url];
  } else if (process.platform === 'darwin') {
    command = 'open';
    commandArgs = [url];
  }
  try {
    const child = spawn(command, commandArgs, { detached: true, stdio: 'ignore', windowsHide: true });
    child.on('error', () => {});
    child.unref();
  } catch (_) {
    // no desktop / no opener: silently keep serving the bridge
  }
}

function applyEvent(event) {
  const existing = cardsByKey.get(event.key);
  if (event.kind === 'update' && !existing) {
    return { ok: true, ignored: true };
  }
  const snapshot = event.snapshot;
  const now = Date.now();
  if (existing) {
    existing.snapshot = snapshot;
    existing.updatedAt = now;
  } else {
    const card = { number: nextNumber, key: event.key, snapshot, updatedAt: now };
    nextNumber += 1;
    cards.push(card);
    cardsByKey.set(event.key, card);
  }
  broadcastState();
  if (event.kind === 'create') openBrowser();
  return { ok: true };
}

function handleEventPost(req, res) {
  let chunks = [];
  let size = 0;
  let tooLarge = false;
  req.on('data', (chunk) => {
    if (tooLarge) return;
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      tooLarge = true;
      chunks = [];
      send(res, 413, 'payload too large');
      req.destroy();
      return;
    }
    chunks.push(chunk);
  });
  req.on('error', () => {});
  req.on('end', () => {
    if (tooLarge || res.destroyed) return;
    let parsed;
    try {
      parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    } catch (_) {
      send(res, 400, 'invalid json');
      return;
    }
    if (!parsed || typeof parsed !== 'object' || !['create', 'update'].includes(parsed.kind)) {
      send(res, 400, 'invalid event');
      return;
    }
    if (typeof parsed.key !== 'string' || !/^[0-9a-f]{16,64}$/.test(parsed.key)) {
      send(res, 400, 'invalid key');
      return;
    }
    const snapshot = validateSnapshot(parsed.snapshot);
    if (!snapshot) {
      send(res, 400, 'invalid snapshot');
      return;
    }
    const outcome = applyEvent({ kind: parsed.kind, key: parsed.key, snapshot });
    send(res, 200, JSON.stringify(outcome), 'application/json; charset=utf-8');
  });
}

function handleSse(req, res, token) {
  if (!tokenOk(token, viewToken)) {
    deny(res);
    return;
  }
  if (shuttingDown) {
    send(res, 503, 'shutting down');
    return;
  }
  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    'Connection': 'keep-alive',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
  });
  res.flushHeaders();
  res.write('retry: 800\n\n');
  res.write(stateFrame());
  sseClients.add(res);
  let removed = false;
  const cleanup = () => {
    if (removed) return;
    removed = true;
    sseClients.delete(res);
  };
  req.on('close', cleanup);
  req.on('aborted', cleanup);
  res.on('close', cleanup);
  res.on('error', cleanup);
}

function handleLease(req, res, token) {
  if (!tokenOk(token, publishToken)) {
    deny(res);
    return;
  }
  if (shuttingDown) {
    send(res, 503, 'shutting down');
    return;
  }
  hadLease = true;
  leases.add(res);
  res.writeHead(200, {
    'Content-Type': 'text/plain; charset=utf-8',
    'Cache-Control': 'no-cache',
    'Connection': 'keep-alive',
  });
  res.flushHeaders();
  let released = false;
  const release = () => {
    if (released) return;
    released = true;
    leases.delete(res);
    if (hadLease && leases.size === 0) shutdown();
  };
  req.on('close', release);
  req.on('aborted', release);
  res.on('close', release);
  res.on('error', release);
}

function handleRequest(req, res) {
  try {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'no-referrer');
    let url;
    try {
      url = new URL(req.url || '/', 'http://127.0.0.1');
    } catch (_) {
      send(res, 400, 'bad request');
      return;
    }
    const route = url.pathname;
    if (req.method === 'GET' && assets.has(route)) {
      const asset = assets.get(route);
      const headers = {
        'Content-Type': asset.contentType,
        'Content-Length': asset.body.length,
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
      };
      if (asset.contentType.startsWith('text/html')) {
        headers['Content-Security-Policy'] =
          "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; form-action 'none'";
        headers['X-Frame-Options'] = 'DENY';
      }
      res.writeHead(200, headers);
      res.end(asset.body);
      return;
    }
    if (req.method === 'GET' && route === '/health') {
      if (!tokenOk(url.searchParams.get('token'), publishToken)) return deny(res);
      send(res, 200, JSON.stringify({ ok: true }), 'application/json; charset=utf-8');
      return;
    }
    if (req.method === 'GET' && route === '/lease') {
      handleLease(req, res, url.searchParams.get('token'));
      return;
    }
    if (req.method === 'GET' && route === '/events') {
      handleSse(req, res, url.searchParams.get('token'));
      return;
    }
    if (req.method === 'POST' && route === '/event') {
      if (!tokenOk(url.searchParams.get('token'), publishToken)) return deny(res);
      handleEventPost(req, res);
      return;
    }
    send(res, 404, 'not found');
  } catch (_) {
    try {
      send(res, 500, 'internal error');
    } catch (_) {
      // ignore
    }
  }
}

function shutdown() {
  if (shuttingDown) return;
  shuttingDown = true;
  clearInterval(heartbeatTimer);
  clearTimeout(startupTimer);
  heartbeatTimer = null;
  startupTimer = null;
  cards.length = 0;
  cardsByKey.clear();
  for (const client of sseClients) {
    try {
      client.end();
    } catch (_) {
      // ignore
    }
  }
  sseClients.clear();
  for (const lease of leases) {
    try {
      lease.destroy();
    } catch (_) {
      // ignore
    }
  }
  leases.clear();
  removeRegistryIfOwned();
  releaseLock();
  const finish = () => process.exit(0);
  try {
    server.close(finish);
  } catch (_) {
    finish();
  }
  try {
    if (server.closeAllConnections) server.closeAllConnections();
  } catch (_) {
    // ignore
  }
  for (const socket of sockets) {
    try {
      socket.destroy();
    } catch (_) {
      // ignore
    }
  }
  setTimeout(finish, 150);
}

async function main() {
  if (!acquireLock()) {
    process.exit(0);
    return;
  }
  if (await existingBridgeAlive()) {
    releaseLock();
    process.exit(0);
    return;
  }
  publishToken = crypto.randomBytes(24).toString('hex');
  viewToken = crypto.randomBytes(24).toString('hex');

  server = http.createServer(handleRequest);
  server.requestTimeout = 0;
  server.headersTimeout = 60000;
  server.keepAliveTimeout = 0;
  server.timeout = 0;
  server.on('connection', (socket) => {
    sockets.add(socket);
    socket.on('close', () => sockets.delete(socket));
  });
  server.on('error', () => {
    releaseLock();
    process.exit(1);
  });
  server.listen(0, '127.0.0.1', () => {
    const address = server.address();
    port = address && typeof address === 'object' ? address.port : 0;
    try {
      writeRegistry();
    } catch (_) {
      releaseLock();
      try {
        server.close();
      } catch (_) {
        // ignore
      }
      process.exit(1);
      return;
    }
    releaseLock();
    heartbeatTimer = setInterval(() => {
      for (const client of sseClients) {
        try {
          client.write(': ping\n\n');
        } catch (_) {
          // ignore
        }
      }
    }, HEARTBEAT_MS);
    startupTimer = setTimeout(() => {
      if (!hadLease) shutdown();
    }, STARTUP_TIMEOUT_MS);
  });
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
process.on('exit', () => {
  if (lockHeld) releaseLock();
});

main();
