#!/usr/bin/env node
'use strict';

/*
 * Headless browser probe for tests (Node.js built-ins + an installed Chrome/Edge).
 * Uses the Chrome DevTools Protocol over the built-in WebSocket client to
 * verify real workbench layout, pixel output, controls, responsive behavior
 * and to capture a screenshot. All browser state stays in a throwaway profile
 * that is removed before exit.
 */

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const { spawn, spawnSync } = require('node:child_process');

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i += 1) {
    const key = argv[i];
    if (key.startsWith('--')) {
      out[key.slice(2)] = argv[i + 1];
      i += 1;
    }
  }
  return out;
}

const args = parseArgs(process.argv);
const url = args.url;
const screenshotPath = args.screenshot;
const expectedCards = Number.parseInt(args['expected-cards'] || '2', 10);
const width = Number.parseInt(args.width || '1440', 10);
const height = Number.parseInt(args.height || '1000', 10);
const narrowWidth = Number.parseInt(args['narrow-width'] || '720', 10);

if (!url || !screenshotPath) {
  process.stderr.write('usage: probe.js --url <url> --screenshot <png> --expected-cards <n> [--browser <path>]\n');
  process.exit(2);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function findBrowser() {
  if (args.browser && fs.existsSync(args.browser)) return args.browser;
  const candidates = [];
  if (process.env.PIXELPAD_BROWSER_EXE) candidates.push(process.env.PIXELPAD_BROWSER_EXE);
  if (process.platform === 'win32') {
    for (const base of [process.env.ProgramFiles, process.env['ProgramFiles(x86)'], process.env.LOCALAPPDATA]) {
      if (!base) continue;
      candidates.push(path.join(base, 'Google', 'Chrome', 'Application', 'chrome.exe'));
      candidates.push(path.join(base, 'Microsoft', 'Edge', 'Application', 'msedge.exe'));
    }
  } else if (process.platform === 'darwin') {
    candidates.push('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome');
    candidates.push('/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge');
  } else {
    candidates.push('/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/microsoft-edge');
  }
  return candidates.find((candidate) => {
    try {
      return fs.statSync(candidate).isFile();
    } catch (_) {
      return false;
    }
  }) || null;
}

function httpJson(port, method, route) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: route, method, timeout: 5000 }, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (chunk) => { body += chunk; });
      res.on('end', () => {
        try {
          resolve(JSON.parse(body));
        } catch (error) {
          reject(new Error(`invalid CDP json: ${body.slice(0, 120)}`));
        }
      });
    });
    req.on('error', reject);
    req.on('timeout', () => {
      req.destroy();
      reject(new Error('CDP HTTP timeout'));
    });
    req.end();
  });
}

class CDP {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 0;
    this.pending = new Map();
  }

  open() {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      ws.addEventListener('open', () => resolve());
      ws.addEventListener('error', () => reject(new Error('CDP websocket error')));
      ws.addEventListener('message', (event) => {
        let message;
        try {
          message = JSON.parse(String(event.data));
        } catch (_) {
          return;
        }
        if (message.id && this.pending.has(message.id)) {
          const { resolve: done, reject: fail } = this.pending.get(message.id);
          this.pending.delete(message.id);
          if (message.error) fail(new Error(`${message.error.message || 'CDP error'}`));
          else done(message.result);
        }
      });
      ws.addEventListener('close', () => {
        for (const { reject: fail } of this.pending.values()) fail(new Error('CDP websocket closed'));
        this.pending.clear();
      });
    });
  }

  send(method, params = {}) {
    return new Promise((resolve, reject) => {
      if (!this.ws || this.ws.readyState !== 1) {
        reject(new Error('CDP websocket not open'));
        return;
      }
      const id = ++this.nextId;
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  close() {
    try {
      this.ws.close();
    } catch (_) {
      // ignore
    }
  }
}

async function evaluate(cdp, expression) {
  const result = await cdp.send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    const description = result.exceptionDetails.exception && result.exceptionDetails.exception.description;
    throw new Error(`page evaluate failed: ${description || result.exceptionDetails.text}`);
  }
  return result.result.value;
}

const LAYOUT_EXPR = `(() => {
  const grid = document.getElementById('cards');
  const gridStyle = window.getComputedStyle(grid);
  const columns = gridStyle.gridTemplateColumns.split(' ').filter(Boolean);
  const cards = Array.from(document.querySelectorAll('.card')).map((card) => {
    const title = card.querySelector('.card-title');
    const chips = Array.from(card.querySelectorAll('.card-meta .chip')).map((el) => el.textContent);
    const stage = card.querySelector('.stage');
    const canvas = card.querySelector('canvas');
    const cardRect = card.getBoundingClientRect();
    const canvasRect = canvas.getBoundingClientRect();
    const context = canvas.getContext('2d');
    const sample = (x, y) => Array.from(context.getImageData(x, y, 1, 1).data);
    return {
      title: title ? title.textContent : '',
      chips,
      stageClass: stage.className,
      cardRect: { x: Math.round(cardRect.x), y: Math.round(cardRect.y), width: Math.round(cardRect.width), height: Math.round(cardRect.height) },
      canvasCss: { width: Math.round(canvasRect.width * 100) / 100, height: Math.round(canvasRect.height * 100) / 100 },
      canvasBacking: { width: canvas.width, height: canvas.height },
      pixel00: sample(0, 0),
      pixel10: canvas.width > 1 ? sample(1, 0) : sample(0, 0),
      pixel22: canvas.width > 2 && canvas.height > 2 ? sample(2, 2) : sample(0, 0),
    };
  });
  return {
    innerWidth: window.innerWidth,
    innerHeight: window.innerHeight,
    scrollWidth: document.documentElement.scrollWidth,
    countDataset: document.body.dataset.count,
    columnCount: new Set(cards.map((card) => card.cardRect.x)).size,
    columns,
    emptyHidden: document.getElementById('empty').hidden,
    cards,
  };
})()`;

async function waitForReady(cdp) {
  const started = Date.now();
  let last = null;
  while (Date.now() - started < 15000) {
    last = await evaluate(cdp, `(() => {
      const cards = Array.from(document.querySelectorAll('.card'));
      const canvases = cards.map((c) => c.querySelector('canvas')).filter(Boolean);
      return {
        cards: cards.length,
        conn: document.getElementById('conn-dot') ? document.getElementById('conn-dot').dataset.state : null,
        drawn: canvases.length === cards.length && canvases.every((c) => c.width > 0 && c.height > 0),
        ready: document.readyState,
      };
    })()`);
    if (last.cards === expectedCards && last.conn === 'open' && last.drawn && last.ready === 'complete') {
      await sleep(200);
      return last;
    }
    await sleep(100);
  }
  throw new Error(`workbench not ready: ${JSON.stringify(last)}`);
}

async function main() {
  const browser = findBrowser();
  if (!browser) throw new Error('no Chromium/Chrome/Edge browser found');
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pixelpad-wb-chrome-'));
  const browserArgs = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--metrics-recording-only',
    '--hide-scrollbars',
    '--force-device-scale-factor=1',
    `--window-size=${width},${height}`,
    '--remote-debugging-port=0',
    `--user-data-dir=${profileDir}`,
    'about:blank',
  ];
  const browserProc = spawn(browser, browserArgs, { stdio: 'ignore', windowsHide: true });
  let cdp = null;
  try {
    const activePortFile = path.join(profileDir, 'DevToolsActivePort');
    let devtoolsPort = null;
    const started = Date.now();
    while (Date.now() - started < 15000) {
      try {
        const lines = fs.readFileSync(activePortFile, 'utf8').split(/\r?\n/);
        if (lines[0] && Number.parseInt(lines[0], 10) > 0) {
          devtoolsPort = Number.parseInt(lines[0], 10);
          break;
        }
      } catch (_) {
        // wait for browser startup
      }
      await sleep(100);
    }
    if (!devtoolsPort) throw new Error('browser did not expose a DevTools port');

    const targets = await httpJson(devtoolsPort, 'GET', '/json/list');
    const page = targets.find((target) => target.type === 'page');
    if (!page) throw new Error('no page target in browser');
    cdp = new CDP(page.webSocketDebuggerUrl);
    await cdp.open();
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width,
      height,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await cdp.send('Page.navigate', { url });
    await waitForReady(cdp);

    const baseline = await evaluate(cdp, LAYOUT_EXPR);

    // Background and zoom controls.
    await evaluate(cdp, `document.querySelector('[data-bg="dark"]').click()`);
    const darkOk = await evaluate(cdp, `Array.from(document.querySelectorAll('.stage')).every((s) => s.classList.contains('dark'))`);
    await evaluate(cdp, `document.querySelector('[data-bg="light"]').click()`);
    const lightOk = await evaluate(cdp, `Array.from(document.querySelectorAll('.stage')).every((s) => s.classList.contains('light'))`);
    await evaluate(cdp, `document.querySelector('[data-bg="checker"]').click()`);
    const checkerOk = await evaluate(cdp, `Array.from(document.querySelectorAll('.stage')).every((s) => s.classList.contains('checker'))`);
    await evaluate(cdp, `document.querySelector('[data-zoom="actual"]').click()`);
    await sleep(150);
    const actualZoomOk = await evaluate(cdp, `Array.from(document.querySelectorAll('.card canvas')).every((c) => {
      const r = c.getBoundingClientRect();
      return Math.abs(r.width - c.width) < 0.6 && Math.abs(r.height - c.height) < 0.6;
    })`);
    await evaluate(cdp, `document.querySelector('[data-zoom="fit"]').click()`);
    await sleep(150);
    const fitZoomOk = await evaluate(cdp, `Array.from(document.querySelectorAll('.card canvas')).every((c) => {
      const r = c.getBoundingClientRect();
      return r.width + 0.6 >= c.width && r.height + 0.6 >= c.height;
    })`);

    // Responsive layout check.
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: narrowWidth,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await sleep(300);
    const narrow = await evaluate(cdp, LAYOUT_EXPR);
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width,
      height,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await sleep(300);
    const restored = await evaluate(cdp, LAYOUT_EXPR);

    const shot = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    const png = Buffer.from(shot.data, 'base64');
    fs.writeFileSync(screenshotPath, png);

    const output = {
      browser,
      url,
      screenshot: screenshotPath,
      screenshotBytes: png.length,
      expectedCards,
      baseline,
      toggles: { darkOk, lightOk, checkerOk, actualZoomOk, fitZoomOk },
      narrow,
      restored,
    };
    process.stdout.write(`${JSON.stringify(output)}\n`);
  } finally {
    if (cdp) {
      try {
        await cdp.send('Browser.close');
      } catch (_) {
        // ignore
      }
      cdp.close();
    }
    try {
      browserProc.kill();
    } catch (_) {
      // ignore
    }
    const deadline = Date.now() + 3000;
    while (Date.now() < deadline && browserProc.exitCode === null) {
      await sleep(50);
    }
    if (browserProc.exitCode === null) {
      try {
        browserProc.kill();
      } catch (_) {
        // ignore
      }
      if (process.platform === 'win32' && browserProc.pid) {
        try {
          spawnSync('taskkill', ['/PID', String(browserProc.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
        } catch (_) {
          // ignore
        }
      }
      const hardDeadline = Date.now() + 1500;
      while (Date.now() < hardDeadline && browserProc.exitCode === null) {
        await sleep(50);
      }
    }
    try {
      fs.rmSync(profileDir, { recursive: true, force: true, maxRetries: 6, retryDelay: 60 });
    } catch (_) {
      // best effort cleanup
    }
  }
}

main().catch((error) => {
  process.stderr.write(`${error && error.stack ? error.stack : error}\n`);
  process.exit(1);
});
