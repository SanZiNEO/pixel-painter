# Pixel Painter

Pixel Painter 是一个教 AI 逐格画像素画的 Skill。模型观察参考图，决定哪些形状要保留、哪些细节可以省，再用 PixelPad 把颜色落到指定格子。你可以在任意一轮审稿，或用编号图定位到一格继续改。

## 作品展示

![菠萝、苹果和橙子的参考照片与 DeepSeek 逐格绘制的 16×16 成品](docs/assets/comparison.png)

苹果来自早期版本，展示了顶凹、宽肩和右上高光的取舍。菠萝和橙子是在绘制方法泛化成 Skill 后完成的。菠萝改稿给叶尖留出空隙，用近色暗示鳞眼。橙子把果皮细节归进几块连续的明暗。

| 样例 | 可编辑画布 |
| --- | --- |
| 菠萝 | [初稿](examples/pineapple/first.json) · [基础](examples/pineapple/01-base.json) · [上色](examples/pineapple/02-color.json) · [精修](examples/pineapple/03-refine.json) |
| 苹果 | [成品](examples/apple/final.json) |
| 橙子 | [基础](examples/orange/01-base.json) · [上色](examples/orange/02-color.json) · [精修](examples/orange/03-refine.json) |

<details>
<summary>查看菠萝和橙子的绘制过程</summary>

![菠萝和橙子从基础绘制到上色和精修的三个阶段](docs/assets/process.png)

</details>

## 用 Skill 绘制

需要支持看图、读文件和运行命令的代理。画板需要 Python 3.10 或更高版本，导出 PNG 还需要 Pillow 10.1 或更高版本。

将完整的 `skills/pixel-painter/` 复制到客户端的技能目录，用 `$pixel-painter` 调用。也可以在仓库里直接让代理读 [SKILL.md](skills/pixel-painter/SKILL.md)。

> 用 `$pixel-painter` 参考这张照片画一个 16×16 的透明底物品图标。先给我看基础稿和上色稿，保留可编辑画布，并给一张带格号的预览。

先确定形体和留白，再处理大明暗，按需精修和描边。每一轮保留独立的 JSON、原尺寸 PNG 和整数倍预览。编号图用于定位，精修时可以按单格、编号范围或离散编号换色。

## 试改一份画布

在仓库根目录运行下面的命令，从菠萝精修稿创建一份锁形副本。

```text
python -m pip install "Pillow>=10.1"
python skills/pixel-painter/scripts/pixelpad.py fork examples/pineapple/03-refine.json work/pineapple.json --lock-shape
python skills/pixel-painter/scripts/pixelpad.py export work/pineapple.json --numbered
python skills/pixel-painter/scripts/pixelpad.py get work/pineapple.json "120,136"
```

打开 `work/pineapple.png` 看原尺寸成品，或用 `work/pineapple-numbered.png` 查格号。`get` 显示格子的坐标与色号，`fill` 按编号改色，`undo` 撤销。再次运行 `fork` 时请使用新的文件名。更多命令见[画板说明](skills/pixel-painter/references/pixelpad.md)。

## 仓库结构

- `skills/pixel-painter/` 包含 Skill 入口、绘制方法和 PixelPad。
- `examples/` 保存可编辑的成品与阶段画布。
- `docs/assets/` 集中保存展示图和参考照片的展示副本。
- `docs/scripts/` 保存展示图生成脚本。重建方法见[展示图维护说明](docs/showcase.md)。

欢迎在 [Issues](https://github.com/SanZiNEO/pixel-painter/issues) 分享原尺寸下的辨认问题。附上目标尺寸、模型、提示词和有权分享的对比图，方便复查是哪一轮出了问题。

仓库目前尚未指定许可证。
