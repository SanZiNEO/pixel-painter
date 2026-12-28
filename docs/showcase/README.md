# 作品展示

画面放大后，单个像素的差异很明显；回到物品栏大小，最先读到的往往是轮廓。打开模型页里的原尺寸 PNG，再和放大图对照，看看你的选择会不会变。

## 同题对照

每行从左到右是**参考原图、无 Skill、有 Skill（带约束）、有 Skill（自由发挥）**。后两列使用同一套 `draw-pixel-art`。带约束的提示还指定了工具和交付检查等要求；自由发挥的提示只指定 Skill、参考图、题材和尺寸。

![五组 16×16 对照：GPT-6.3 Astra 的猫，以及 DeepSeek 的猫、苹果、菠萝和香蕉](overview-4col.png)

| 制作模型 | 16×16 作品与过程 |
| --- | --- |
| GPT-6.3 Astra | [猫咪](gpt-6.3-astra/README.md#cat-16) |
| DeepSeek V4.1 Flash 1214 | [猫咪及三次自由创作](deepseek-v4.1-flash-1214/README.md#cat-16-retest) · [苹果](deepseek-v4.1-flash-1214/README.md#apple-16) · [菠萝](deepseek-v4.1-flash-1214/README.md#pineapple-16) · [香蕉](deepseek-v4.1-flash-1214/README.md#banana-16) |

DeepSeek 猫咪的三次自由创作共用同一张参考图和前两份对照稿。它们展示的是同一条提示词下的不同结果，不是三轮修改。

### 扳手与电炉 · 16×16

左：无 Skill，右：有 Skill（按任务要求分组）。两题各只给一次初始提示，没有追加人工修改意见；作为独立的两题展示，不计入 16 组跨题材对照。

[查看总图、原尺寸贴图、电炉四向图和绘制过程](gpt-6.3-astra/wrench-furnace-16/README.md)

## GPT-6.3 Astra 的水果自由创作

![GPT-6.3 Astra 的 16×16 苹果、菠萝和香蕉](gpt-6.3-astra/fruits-16/free-fruits-strip.png)

这组三张作品没有同模型的另外两种画法。[查看原尺寸透明 PNG 和十张阶段图](gpt-6.3-astra/README.md#fruits-16)。

### GPT-6.3 Astra 跨题材对照

[按题材查看参考图、两版原尺寸作品和画布修订](gpt-6.3-astra/cross-subject/README.md)。从人物、动物到完整场景，每一组都使用同一张参考图和 PixelPad MCP。

### 精灵弓箭手 · 64×64

![单视角精灵弓箭手参考图与两幅 64×64 半身像：参考图、无 Skill、有 Skill](gpt-6.3-astra/archer-64/compare.png)

[对照两张透明原图、真实提示词与完整绘制过程](gpt-6.3-astra/README.md#archer-64)

### 精灵弓箭手 · 48×48

![同一张 AI 三视图下的三版精灵弓箭手：仅填色工具、加载 Skill 自由取景、加载 Skill 明确取景](gpt-6.3-astra/archer-48/compare-cab.png)

[查看三条提示词、透明原图和绘制过程](gpt-6.3-astra/README.md#archer-48)

## 更多作品

- [DeepSeek V4.1 Flash 1214](deepseek-v4.1-flash-1214/README.md#supplement)：16×16 的首轮猫咪与葡萄，以及 [32×32 的猫咪、菠萝、香蕉和葡萄](deepseek-v4.1-flash-1214/README.md#size-32x32)。
- [GPT-6.2 Sol](gpt-6.2-sol/README.md#cat-16)：16×16 猫咪，比较无 Skill 和带约束的两幅作品。

## 参考图来源

猫咪参考图由 AI 生成。苹果和菠萝使用网络参考照片。香蕉参考照片 [Banana-Single](https://commons.wikimedia.org/wiki/File:Banana-Single.jpg) 来自 Wikimedia Commons，作者 Evan-Amos，采用 [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) 许可，对照图中做了等比缩放。该许可针对香蕉参考照片，不代表项目的整体许可。

[查看评测方法](../evaluation.md) · [返回项目主页](../../README.md)
