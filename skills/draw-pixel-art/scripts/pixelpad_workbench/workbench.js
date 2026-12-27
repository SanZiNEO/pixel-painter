(() => {
  'use strict';

  const cardsEl = document.getElementById('cards');
  const emptyEl = document.getElementById('empty');
  const connDot = document.getElementById('conn-dot');
  const connText = document.getElementById('conn-text');

  const view = { bg: 'checker', zoom: 'fit' };
  const entries = new Map();
  let order = [];

  function readToken() {
    const match = /[#&]t=([0-9a-fA-F]+)/.exec(window.location.hash || '');
    return match ? match[1] : null;
  }

  function setConn(state, text) {
    connDot.dataset.state = state;
    connText.textContent = text;
  }

  function padNumber(value) {
    const text = String(value);
    return text.length < 2 ? `0${text}` : text;
  }

  function formatTime(ms) {
    try {
      return new Date(ms).toLocaleTimeString('zh-CN', {
        hour12: false,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      });
    } catch (_) {
      return '';
    }
  }

  function parseColor(entry) {
    if (typeof entry !== 'string' || entry === 'transparent') return [0, 0, 0, 0];
    const match = /^#([0-9a-fA-F]{6})$/.exec(entry);
    if (!match) return [0, 0, 0, 0];
    const value = parseInt(match[1], 16);
    return [(value >> 16) & 255, (value >> 8) & 255, value & 255, 255];
  }

  function createEntry(number) {
    const el = document.createElement('article');
    el.className = 'card';
    el.dataset.number = String(number);

    const head = document.createElement('header');
    head.className = 'card-head';

    const title = document.createElement('div');
    title.className = 'card-title';

    const meta = document.createElement('div');
    meta.className = 'card-meta';
    const sizeChip = document.createElement('span');
    sizeChip.className = 'chip';
    const revChip = document.createElement('span');
    revChip.className = 'chip';
    const timeChip = document.createElement('span');
    timeChip.className = 'chip';
    meta.append(sizeChip, revChip, timeChip);
    head.append(title, meta);

    const stage = document.createElement('div');
    stage.className = 'stage checker';
    const canvas = document.createElement('canvas');
    canvas.className = 'pixel-canvas';
    stage.append(canvas);

    el.append(head, stage);
    const ctx = canvas.getContext('2d');
    return {
      number,
      el,
      title,
      sizeChip,
      revChip,
      timeChip,
      stage,
      canvas,
      ctx,
      width: 0,
      height: 0,
      updatedAt: -1,
      rev: -1,
      drawn: false,
    };
  }

  function drawCard(entry, card) {
    const { width, height, palette, grid } = card;
    if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1) return;
    if (!Array.isArray(palette) || !Array.isArray(grid) || grid.length !== width * height) return;

    if (entry.width !== width || entry.height !== height) {
      entry.canvas.width = width;
      entry.canvas.height = height;
      entry.width = width;
      entry.height = height;
      entry.drawn = false;
    }
    if (entry.drawn && entry.rev === card.rev && entry.updatedAt === card.updatedAt) return;

    const rgba = new Uint8ClampedArray(width * height * 4);
    const lookup = palette.map(parseColor);
    for (let i = 0; i < grid.length; i += 1) {
      const color = lookup[grid[i]] || [0, 0, 0, 0];
      const offset = i * 4;
      rgba[offset] = color[0];
      rgba[offset + 1] = color[1];
      rgba[offset + 2] = color[2];
      rgba[offset + 3] = color[3];
    }
    const image = new ImageData(rgba, width, height);
    entry.ctx.putImageData(image, 0, 0);
    entry.drawn = true;
    entry.rev = card.rev;
    entry.updatedAt = card.updatedAt;
  }

  function layoutEntry(entry) {
    if (!entry.width || !entry.height) return;
    let scale = 1;
    if (view.zoom === 'fit') {
      const styles = window.getComputedStyle(entry.stage);
      const padX = parseFloat(styles.paddingLeft) + parseFloat(styles.paddingRight);
      const padY = parseFloat(styles.paddingTop) + parseFloat(styles.paddingBottom);
      const availW = Math.max(1, entry.stage.clientWidth - padX);
      const availH = Math.max(120, Math.min(440, window.innerHeight * 0.52) - padY);
      scale = Math.max(1, Math.min(Math.floor(availW / entry.width), Math.floor(availH / entry.height)));
      if (!Number.isFinite(scale) || scale < 1) scale = 1;
    }
    entry.canvas.style.width = `${entry.width * scale}px`;
    entry.canvas.style.height = `${entry.height * scale}px`;
    entry.stage.classList.toggle('actual', view.zoom === 'actual');
  }

  function layoutAll() {
    for (const entry of entries.values()) layoutEntry(entry);
  }

  function applyViewClasses() {
    for (const entry of entries.values()) {
      entry.stage.classList.remove('checker', 'light', 'dark');
      entry.stage.classList.add(view.bg);
      entry.stage.classList.toggle('actual', view.zoom === 'actual');
    }
  }

  function applyState(payload) {
    if (!payload || !Array.isArray(payload.cards)) return;
    const incoming = payload.cards.filter((card) => card && Number.isInteger(card.number));
    const incomingNumbers = new Set(incoming.map((card) => card.number));

    for (const [number, entry] of entries) {
      if (!incomingNumbers.has(number)) {
        entry.el.remove();
        entries.delete(number);
      }
    }

    const nextOrder = [];
    for (const card of incoming) {
      if (nextOrder.includes(card.number)) continue;
      nextOrder.push(card.number);
      let entry = entries.get(card.number);
      if (!entry) {
        entry = createEntry(card.number);
        entries.set(card.number, entry);
        applyViewClasses();
      }
      entry.title.textContent = `画板 ${padNumber(card.number)}`;
      entry.sizeChip.textContent = `${card.width}×${card.height}`;
      entry.revChip.textContent = `r${card.rev}`;
      entry.timeChip.textContent = formatTime(card.updatedAt);
      entry.canvas.setAttribute('aria-label', `画板 ${padNumber(card.number)} 预览`);
      drawCard(entry, card);
    }

    const cards = Array.from(entries.values());
    cards.sort((a, b) => a.number - b.number);
    for (let i = 0; i < cards.length; i += 1) {
      const node = cards[i].el;
      const current = cardsEl.children[i] || null;
      if (current !== node) cardsEl.insertBefore(node, current);
    }
    order = nextOrder;
    emptyEl.hidden = cards.length > 0;
    document.body.dataset.count = String(Math.min(cards.length, 3));
    layoutAll();
    window.requestAnimationFrame(layoutAll);
  }

  function setBg(mode) {
    if (!['checker', 'light', 'dark'].includes(mode)) return;
    view.bg = mode;
    document.querySelectorAll('[data-bg]').forEach((button) => {
      const active = button.dataset.bg === mode;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    applyViewClasses();
  }

  function setZoom(mode) {
    if (!['fit', 'actual'].includes(mode)) return;
    view.zoom = mode;
    document.querySelectorAll('[data-zoom]').forEach((button) => {
      const active = button.dataset.zoom === mode;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    layoutAll();
  }

  document.querySelectorAll('[data-bg]').forEach((button) => {
    button.addEventListener('click', () => setBg(button.dataset.bg));
  });
  document.querySelectorAll('[data-zoom]').forEach((button) => {
    button.addEventListener('click', () => setZoom(button.dataset.zoom));
  });
  window.addEventListener('resize', layoutAll);

  function connect() {
    const token = readToken();
    if (!token) {
      setConn('error', '缺少访问令牌，请从 MCP 自动打开工作台');
      return;
    }
    const source = new EventSource(`/events?token=${encodeURIComponent(token)}`);
    source.addEventListener('state', (event) => {
      try {
        applyState(JSON.parse(event.data));
        setConn('open', '实时连接');
      } catch (_) {
        setConn('error', '数据解析失败，等待重连…');
      }
    });
    source.onopen = () => setConn('open', '实时连接');
    source.onerror = () => setConn('error', '连接中断，正在重连…');
  }

  applyViewClasses();
  connect();
})();
