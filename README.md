# Pixel Painter · 像素画工坊

面向 LLM 的逐格像素画工作流：让模型直接观察参考图，自己决定形体、色板和每个格子的落点，再用画板工具保存可编辑的阶段稿。

| 一把香蕉 | 橙子 | 菠萝初稿 | 菠萝改稿 |
|:---:|:---:|:---:|:---:|
| ![香蕉](examples/banana-bunch-16x.png) | ![橙子](examples/orange-16x.png) | ![菠萝初稿](examples/pineapple/first-16x.png) | ![菠萝改稿](examples/pineapple/03-refine-16x.png) |
| [画布](examples/banana-bunch.json) | [画布](examples/orange.json) | [画布](examples/pineapple/first.json) | [画布](examples/pineapple/03-refine.json) |

这些图标的原尺寸都是 16×16。菠萝改稿收窄了果身，把两侧留给空白，用相近的橙金色暗示鳞眼。可以逐轮对照[基础稿](examples/pineapple/01-base-16x.png)、[上色稿](examples/pineapple/02-color-16x.png)和[精修稿](examples/pineapple/03-refine-16x.png)。

## 用 Skill 绘制

将完整的 [pixel-painter](skills/pixel-painter/) 目录放入客户端的 Skills 目录，或让支持看图和运行 Python 的代理从 [SKILL.md](skills/pixel-painter/SKILL.md) 开始。示例请求：

> 用 $pixel-painter 画一个 16×16 的透明底菠萝图标。先让我看基础稿和上色稿，保留可编辑画布，再给一张带格号的预览。

## 工作方式

1. 先看当前阶段的方法，再直接看参考图；不用程序从参考图取色、描边或生成底稿。
2. 第一轮先做能辨认的形体和负形，第二轮处理大明暗与冷暖，第三轮只做有理由的精修，描边按需进行。
3. 每一轮保存独立的 JSON、原尺寸 PNG 和整数倍预览；编号图只用于精准定位，不进入成品。
4. 画板只执行模型已经决定的格子操作，不代替模型判断形状、颜色或光影。

## 试改一份画布

需要 Python 3.10+，导出 PNG 还需要 Pillow 10.1+。在仓库根目录运行以下 PowerShell 命令，副本和预览会写入 `work/`，不会改动原稿：

```powershell
python -m pip install "Pillow>=10.1"
$pixelpad = (Resolve-Path './skills/pixel-painter/scripts/pixelpad.py').Path
python -X utf8 $pixelpad fork examples/pineapple/03-refine.json work/pineapple.json --lock-shape
python -X utf8 $pixelpad export work/pineapple.json --numbered
python -X utf8 $pixelpad get work/pineapple.json "120,136"
```

打开 `work/pineapple-numbered.png` 查格号。`get` 读取格子，`fill` 改色，`undo` 撤销。`--lock-shape` 保留透明区域；要改外形就另建不锁形的副本。`fork` 不覆盖同名画布。更多操作见[画板说明](skills/pixel-painter/references/pixelpad.md)。

## 仓库边界

本仓库只保存可复用的 Skill、工具和脱敏后的测试产物。临时工作目录、聊天记录、用户提供的原始参考图和教材原文通过 `.gitignore` 排除；需要复现实验时，请另行提供对应参考图。
