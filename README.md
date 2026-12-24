# pixel-art

面向 LLM 的逐格像素画工作流：让模型直接观察参考图，自己决定形体、色板和每个格子的落点，再用画板工具保存可编辑的阶段稿。

## 目录

- `skills/pixel-painter/`：像素画 Skill、分轮方法和 `pixelpad.py` 画板工具。
- `examples/`：可编辑的水果画布、原尺寸 PNG 和 16 倍预览。

## 工作方式

1. 先看当前阶段的方法，再直接看参考图；不用程序从参考图取色、描边或生成底稿。
2. 第一轮先做能辨认的形体和负形，第二轮处理大明暗与冷暖，第三轮只做有理由的精修，描边按需进行。
3. 每一轮保存独立的 JSON、原尺寸 PNG 和整数倍预览；编号图只用于精准定位，不进入成品。
4. 画板只执行模型已经决定的格子操作，不代替模型判断形状、颜色或光影。

## 使用

需要 Python 3.10+ 和 Pillow 10.1+：

```powershell
$pixelpad = (Resolve-Path './skills/pixel-painter/scripts/pixelpad.py').Path
python -X utf8 $pixelpad --help
```

在独立的测试目录中运行 `new`、`fork`、`px`、`fill`、`batch`、`view` 和 `export`。具体参数见 `skills/pixel-painter/references/pixelpad.md`。

## 仓库边界

本仓库只保存可复用的 Skill、工具和脱敏后的测试产物。临时工作目录、聊天记录、用户提供的原始参考图和教材原文通过 `.gitignore` 排除；需要复现实验时，请另行提供对应参考图。
