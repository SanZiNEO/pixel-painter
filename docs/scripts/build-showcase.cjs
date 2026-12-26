const { chromium } = require('playwright');
const { execFileSync } = require('node:child_process');
const { readFileSync } = require('node:fs');
const { mkdtemp, rm } = require('node:fs/promises');
const { tmpdir } = require('node:os');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const assets = path.join(root, 'docs/assets');
const model = { id: 'deepseek-v4.1-flash-1214', label: 'DeepSeek V4.1 Flash 1214' };
const canvases = path.join(root, 'examples', model.id);
const showcase = path.join(assets, model.id);
const pixelpad = path.join(root, 'skills/draw-pixel-art/scripts/pixelpad.py');
const python = process.env.PIXELPAD_PYTHON || 'python';
const stages = ['01-base', '02-color', '03-refine'];
const fruits = [
  ['pineapple', '菠萝', stages, '#eef5e8', '#426d32'],
  ['apple', '苹果', ['final'], '#fdf0ee', '#a3313d'],
  ['orange', '橙子', stages, '#fff4df', '#985019'],
];

function image(filename) {
  const type = filename.endsWith('.jpg') ? 'jpeg' : 'png';
  const data = readFileSync(filename).toString('base64');
  return `<img alt="" src="data:image/${type};base64,${data}">`;
}

function column([fruit, label, steps, paper, ink], scratch) {
  const directory = path.join(canvases, fruit);
  const board = JSON.parse(readFileSync(path.join(directory, `${steps.at(-1)}.json`)));
  const cells = board.grid.flat().filter(Boolean);
  const used = new Set(cells);
  const palette = board.palette.filter(entry => used.has(entry.i))
    .map(entry => `<i style="background:${entry.v}"></i>`).join('');
  const heading = `<header>${label}<small>${fruit.toUpperCase()}</small></header>`;
  const previews = steps.map(step => {
    const canvas = path.join(directory, `${step}.json`);
    const preview = path.join(scratch, `${fruit}-${step}.png`);
    execFileSync(python, [pixelpad, 'view', canvas, preview]);
    return image(preview);
  });
  const captions = ['基础稿', '上色稿', '精修稿'];
  const start = `<article style="--paper:${paper};--ink:${ink}">${heading}`;
  const comparison = `${start}
    <div class="photo">${image(path.join(assets, 'references', `${fruit}.jpg`))}</div>
    <div class="sprite"><span></span>${previews.at(-1)}</div>
    <footer><div class="palette">${palette}</div>${used.size} 色 · ${cells.length} 格</footer>
  </article>`;
  const process = steps.length === 1 ? '' : `${start}${previews.map((preview, number) => `
    <div class="stage"><div>${preview}</div><strong>${captions[number]}</strong></div>`).join('')}
  </article>`;
  return { comparison, process };
}

const style = `
  * { box-sizing:border-box }
  body { margin:0; font:16px 'Microsoft YaHei',sans-serif; color:#25332e }
  section { display:grid; grid-auto-columns:1fr; width:960px; background:white; outline:1px solid #d9dedb; outline-offset:-1px }
  section.process { width:720px }
  .model { grid-column:1/-1; padding:12px 22px; color:#25332e; background:#f3f5f3; font-size:18px; font-weight:700; border-bottom:1px solid #d9dedb }
  article { min-width:0; position:relative }
  article+article:before { content:''; position:absolute; height:100%; width:1px; background:#d9dedb; z-index:2 }
  header,footer { display:flex; align-items:center; padding:0 22px; gap:12px }
  header { height:56px; font-size:19px; font-weight:700; color:var(--ink) }
  small { margin-left:auto; color:#57615d; font:700 15px Consolas,monospace; letter-spacing:1px }
  .photo,.sprite,.stage,.stage div { display:grid; place-items:center }
  .photo { height:192px; padding-bottom:18px }
  .photo img { width:192px; height:174px; object-fit:contain }
  .sprite { height:218px; padding-top:10px; position:relative; background-color:var(--paper);
    background-image:radial-gradient(#273d3820 1px,transparent 1px); background-size:12px 12px; background-position:center }
  .sprite span { position:absolute; display:grid; place-items:center; top:-16px; width:40px; height:32px; background:var(--ink) }
  .sprite span:after { content:''; width:18px; height:12px; background:white; clip-path:polygon(0 0,33% 0,33% 33%,67% 33%,67% 0,100% 0,100% 50%,83% 50%,83% 75%,67% 75%,67% 100%,33% 100%,33% 75%,17% 75%,17% 50%,0 50%) }
  .sprite img,.stage img { image-rendering:pixelated; width:160px; height:160px }
  footer { height:54px; font-size:15px; justify-content:space-between; font-weight:600; font-variant-numeric:tabular-nums }
  .palette { display:flex; height:16px; width:153px }
  .palette i { flex:1 }
  .stage { height:176px; border-top:1px solid #e1e6df; padding:12px 0; gap:6px }
  .stage div { width:120px; height:120px; border:1px solid #dce1dc; background:white }
  .stage img { width:112px; height:112px }
  .stage:last-child { background:var(--paper) }
  .stage strong { font-size:15px; color:var(--ink) }
`;

async function build() {
  const scratch = await mkdtemp(path.join(tmpdir(), 'pixel-painter-showcase-'));
  let browser;
  try {
    const columns = fruits.map(fruit => column(fruit, scratch));
    browser = await chromium.launch();
    const page = await browser.newPage({ viewport: { width: 960, height: 640 }, deviceScaleFactor: 2 });
    for (const name of ['comparison', 'process']) {
      const panels = columns.map(item => item[name]).filter(Boolean);
      await page.setContent(`<style>${style}</style><section class="${name}" style="grid-template-columns:repeat(${panels.length},1fr)"><div class="model">${model.label}</div>${panels.join('')}</section>`);
      await page.evaluate(() => Promise.all([...document.images].map(item => item.decode())));
      await page.locator('section').screenshot({ path: path.join(showcase, `${name}.png`) });
    }
  } finally {
    try {
      await browser?.close();
    } finally {
      await rm(scratch, { recursive: true, force: true });
    }
  }
}

build().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
