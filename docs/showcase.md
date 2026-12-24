# 维护展示图

画布按模型存放在 `examples/<模型>/`，生成的展示图放到 `docs/assets/<模型>/`。参考照片的展示副本放到 `docs/assets/references/`，方便多个模型使用同一张图进行对照。

生成脚本通过 PixelPad 渲染 DeepSeek V4.1 Flash 1214 的画布，再组合照片与像素稿。增加一组模型时，使用对应的目录名，在生成脚本中指定实际使用的模型版本和该组画布。

需要 Python 3.10+、Pillow 10.1+、Node.js 18+、Playwright 的 Chromium，以及支持中文的系统字体。在仓库根目录运行以下命令。

```text
python -m pip install "Pillow>=10.1"
npm install --no-save --no-package-lock playwright@1.62.1
npx playwright install chromium
node docs/scripts/build-showcase.cjs
```

输出 `docs/assets/deepseek-v4.1-flash-1214/` 下的 `comparison.png` 和 `process.png`。如果 Python 使用其他启动命令，将 `PIXELPAD_PYTHON` 设为对应的可执行文件路径。
