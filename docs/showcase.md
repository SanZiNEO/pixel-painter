# 维护展示图

更新 `examples/` 中的画布，并将参考照片的展示副本放到 `docs/assets/references/`。生成脚本会用 PixelPad 渲染画布，再组合照片与像素稿。

需要 Python 3.10+、Pillow 10.1+、Node.js 18+、Playwright 的 Chromium，以及支持中文的系统字体。在仓库根目录运行以下命令。

```text
python -m pip install "Pillow>=10.1"
npm install --no-save --no-package-lock playwright@1.62.1
npx playwright install chromium
node docs/scripts/build-showcase.cjs
```

输出为 `docs/assets/comparison.png` 和 `docs/assets/process.png`。如果 Python 的启动命令不是 `python`，将 `PIXELPAD_PYTHON` 设为对应的可执行文件路径。
