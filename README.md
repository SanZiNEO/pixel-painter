# Pixel Painter

**让大语言模型直接绘制 16×16 和 32×32 像素画。**

Pixel Painter 主要面向游戏物品、方块纹理和图标。给出一句描述或一张参考图，模型就能借助 `draw-pixel-art` 在 PixelPad 上逐格绘制。画完可以导出 PNG，也可以保留画布，继续修改局部。

物品栏里只显示 16×16 的图标，就按 16×16 画。需要给材质和装饰多留一些空间，可以从 32×32 开始。

![GPT-6.3 Astra 参考照片绘制的三张 16×16 像素画放大图：苹果、菠萝和香蕉](docs/showcase/gpt-6.3-astra/fruits-16/free-fruits-strip.png)

**16×16 原尺寸**　![苹果](docs/showcase/gpt-6.3-astra/fruits-16/free-apple.png)　![菠萝](docs/showcase/gpt-6.3-astra/fruits-16/free-pineapple.png)　![香蕉](docs/showcase/gpt-6.3-astra/fruits-16/free-banana.png)　[查看 GPT-6.3 Astra 的绘制过程](docs/showcase/gpt-6.3-astra/README.md#fruits-16)

**为什么用语言模型画？** 16×16 的画布只有 256 格。拿上面的苹果来说，果柄要占几格？顶部要留多深的凹口，才能让人一眼看出果柄长在哪里？PixelPad 不会自动缩小参考图。模型要在有限的格子里决定哪些特征值得突出，哪些细节可以省去。

[快速开始](#快速开始) · [作品展示](#作品展示) · [如何给模型反馈](#如何给模型反馈) · [继续编辑](#继续编辑) · [画板命令](#画板命令) · [绘画指南](#绘画指南) · [常见问题](#常见问题) · [参与项目](#参与项目) · [许可与图片来源](#许可与图片来源)

## 快速开始

你需要一个能读取本地文件、运行命令并把图片交给模型查看的代理。PixelPad 使用 Python 3.10 或更高版本；看预览和导出 PNG 还需要 Pillow 10.1 或更高版本。无需配置 MCP。

1. 下载或克隆本仓库，在仓库根目录打开代理。
2. 在代理实际使用的 Python 环境中安装 Pillow：

   ```text
   python -m pip install "Pillow>=10.1"
   ```

3. 试画一个苹果。把下面这句话发给代理：

   > 加载 `skills/draw-pixel-art/SKILL.md`，参考 `docs/assets/references/apple.jpg` 画一个 16×16 的苹果，自由发挥。

   换图时，把路径改为你的图片路径，再指定题材和尺寸。没有参考图也可以直接描述想画的东西。

4. 打开代理返回的 PNG，先按实际尺寸看一遍。想继续改时，保留同名的 JSON 画布。

要在其他项目使用，把整个 [`skills/draw-pixel-art/`](skills/draw-pixel-art/) 目录复制过去，保留 `SKILL.md`、`references/` 和 `scripts/` 的相对位置。它遵循 [Agent Skills 规范](https://agentskills.io/specification)。不支持自动发现 Skill 的客户端也可以直接读取 `SKILL.md`。

Gemini CLI、Claude Code、Codex 和 VS Code 的安装位置，以及可选的本地 MCP 配置，见[客户端接入指南](docs/integrations.md)。

## 作品展示

### 扳手与电炉：从图标到方块

扳手只用一张 16×16 的透明贴图。电炉的六个面各用一张 16×16 贴图，再用 Blockforge 拼成方块。两题都只给了一次初始提示，没有追加人工修改意见。

<a href="docs/showcase/gpt-6.3-astra/wrench-furnace-16/README.md"><img src="docs/showcase/gpt-6.3-astra/wrench-furnace-16/overview.png" width="520" alt="扳手与电炉总览：左列为无 Skill，右列为有 Skill"></a>

左：无 Skill，右：有 Skill（按任务要求分组）

[查看原尺寸贴图、电炉四向图和绘制过程](docs/showcase/gpt-6.3-astra/wrench-furnace-16/README.md)

### 16×16 画法对照

开头的三张水果图是 GPT-6.3 Astra 的自由发挥稿。下面是另外五组对照。留意两排猫：面对同一张参考图，有的画法保留了前爪，有的把空间留给了整张脸。

![五组 16×16 像素画横向对照，依次为参考原图、无 Skill、有 Skill 带约束和有 Skill 自由发挥](docs/showcase/overview-4col.png)

后两列用的是同一套 `draw-pixel-art`。**带约束**的提示词还指定了工具、输出和检查方式；**自由发挥**只给出 Skill、参考图、题材和尺寸。每张图都是一次独立创作，适合比较画法，不代表模型的平均水平。

[全部作品与原尺寸 PNG](docs/showcase/README.md) · [DeepSeek V4.1 Flash 1214](docs/showcase/deepseek-v4.1-flash-1214/README.md) · [GPT-6.3 Astra](docs/showcase/gpt-6.3-astra/README.md) · [GPT-6.2 Sol](docs/showcase/gpt-6.2-sol/README.md)

### 跨题材对照

[16 组跨题材对照](docs/showcase/gpt-6.3-astra/cross-subject/README.md)涵盖从 16×16 图标到 96×96 场景的不同尺寸。每题都可以对照参考图、无 Skill 和有 Skill 的成品，以及两版的完整绘制过程。想先看 32×32 的例子，可以从 [09 玻璃药水瓶](docs/showcase/gpt-6.3-astra/cross-subject/README.md#topic-09) 和 [10 宝石短剑](docs/showcase/gpt-6.3-astra/cross-subject/README.md#topic-10) 开始。

### 人物与场景

更大的画布也能用来画人物和场景。细节越多，效果越依赖模型的构图和空间判断，绘制时也可能消耗更多 Token。下面两组用同一个角色，展示 48×48 和 64×64 下的取景与细节处理。

- [精灵弓箭手 · 48×48](docs/showcase/gpt-6.3-astra/README.md#archer-48)：同一张三视图，比较只用填色工具、加载 Skill 自由取景和明确要求胸像裁切的三种画法。
- [精灵弓箭手 · 64×64](docs/showcase/gpt-6.3-astra/README.md#archer-64)：同一张单视角参考图、同一套 PixelPad MCP 工具，分别在不加载和加载 Skill 的情况下绘制。可对照成品、提示词和完整绘制过程。

## 如何给模型反馈

**先让模型画一版，再决定要不要多说。** 如果你有明确用途，就说清哪些条件不能变，比如“放在深色物品栏里，按 16×16 原尺寸看也要认得出果柄”。

如果模型容易被长指令分散注意力，先让它自由发挥。需要引导时，可以从下面两种做法里选一种。

**开画前，告诉它哪里做减法。** 比起列出每一步操作，说明什么最重要、什么可以舍弃，往往更有用。

> 画这只猫时，保留耳尖、眼距和圆脸的轮廓。位置不够就省掉细碎的毛纹，不用画出每根胡须。

**每轮有了候选稿，指出一个具体问题。** 先看 1× 原尺寸能不能认出来，再放大检查边缘、明暗和零散像素。告诉模型哪里已经画对了，这一轮只改哪一处。

> 菠萝的叶冠和外形先保留。果身上的亮点排得太整齐，看起来像玉米。把几处亮点错开，和上一版并排给我看。

同一轮可以试改多次。如果新稿反而更难辨认，就退回前一版，再试另一种改法。你不必把这些建议全部写进第一条提示词。

## 继续编辑

PixelPad 把画布、预览和导出图分开保存。以 `work/item.json` 为例：

| 你要做什么 | 保留或打开什么 |
| --- | --- |
| 换个会话接着画 | `work/item.json`，包含像素、调色板，以及可选的部件标注和设计记录 |
| 看刚才的修改，或保留撤销记录 | `work/_pixelpad/item/`，包含原尺寸、放大、棋盘格预览和操作历史 |
| 在游戏或其他项目里使用 | `work/item.png`，不带棋盘格、编号或标注的透明成品 |

画布可以记录每个像素属于哪个部件。比如给苹果的果身、叶片和果柄分别做标记后，你可以让代理“把叶子向左移一格，果柄不要动”。如果只画一个小图标，也可以直接落笔，不必先给每个部件命名。

## 画板命令

用代理创作时可以跳过这一节。想先确认画板能用，在仓库根目录运行以下命令。示例会在新的 16×16 画布上画一条由五个红黄像素组成的短线。

```text
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" create "work/item.json" --size 16x16 --palette "1=#C13436;2=#FBB244"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" paint "work/item.json" --do "row 3 4 1 1 2 2 1"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" export "work/item.json" --scale 8
```

打开 `work/item.png` 查看原图，或打开 `work/item-8x.png` 查看 128×128 的最近邻放大图。再次试画时，换一个画布文件名，避免与已有作品重名。

<details>
<summary>进阶示例：标记部件、局部换色、锁定轮廓和比较版本</summary>

下面用色块代表饼底、奶酪、番茄和罗勒叶。先看每个像素属于哪个部件，再锁定轮廓，只给叶片换色，最后把两个版本放在一起比较。

```text
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" create "work/demo.json" --size 32x32 --palette "1=#C97A34;2=#F4C44E;3=#D6382E;4=#4D9832" --goal "32x32 切片示例"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" design "work/demo.json" --must-keep "罗勒叶压住番茄" --relations "leaf_1 压在 tomato 之上"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" paint "work/demo.json" --do "obj crust role=support" "rect 4 4 4 20 1" "obj cheese role=support" "rect 8 6 16 14 2" "obj tomato role=hero z=2" "rect 12 9 6 6 3" "obj leaf_1 role=hero z=3" "rect 15 11 5 4 4"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" inspect "work/demo.json"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" view "work/demo.json" "work/demo-semantic.png" --mode semantic
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" view "work/demo.json" "work/demo-leaf.png" --mode numbered --obj leaf_1
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" branch "work/demo.json" "work/02-color.json" --lock-shape --stage color
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" paint "work/02-color.json" --do "colors 5=#76C442" "replace obj:leaf_1 4 5"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" export "work/02-color.json" --scale 16
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" board "work/review.png" "work/demo.json" "work/02-color.json" --labels "基础稿,上色稿" --recommend 2
```

`work/demo-semantic.png` 显示部件归属，`work/demo-leaf.png` 显示叶片附近的像素编号。`work/02-color.png` 是新版本，`work/review.png` 把两版排在一起。完整选区、撤销和视图参数见 [PixelPad 操作手册](skills/draw-pixel-art/references/pixelpad.md)。

</details>

## 绘画指南

想了解模型怎样做取舍，从 [Skill 入口](skills/draw-pixel-art/SKILL.md) 开始，也可以直接按遇到的问题查阅。

| 遇到的问题 | 对应的画法 |
| --- | --- |
| 原图信息太多，画不下 | [构图与摆放](skills/draw-pixel-art/references/00-composition.md) · [按尺寸分配细节](skills/draw-pixel-art/references/topic-scale-and-structure.md) |
| 轮廓看起来像另一种东西 | [基础造型](skills/draw-pixel-art/references/01-foundation.md) · [形体概括与夸张](skills/draw-pixel-art/references/topic-form-and-exaggeration.md) |
| 画面扁平，纹理重复 | [光影与色彩](skills/draw-pixel-art/references/02-color.md) · [材质、重复纹理与无缝地块](skills/draw-pixel-art/references/topic-materials.md) |
| 越改越乱，不知道保留哪一版 | [精修](skills/draw-pixel-art/references/03-refine.md) · [诊断与针对性修改](skills/draw-pixel-art/references/topic-diagnosis.md) |
| 换成浅色或深色背景就看不清边缘 | [可选描边与背景适配](skills/draw-pixel-art/references/04-outline.md) |

## 常见问题

| 问题 | 常见原因 | 解决办法 |
| --- | --- | --- |
| 代理找不到 Skill | 客户端没有自动发现该目录 | 直接给出 `SKILL.md` 的实际路径，确认同级的 `references/` 和 `scripts/` 都在。 |
| 能保存 JSON，却没有预览 | 运行画板的 Python 缺少 Pillow，或关闭了预览 | 在同一个 Python 环境安装 Pillow，检查 `--no-preview` 和 `PIXELPAD_NO_PREVIEW`。 |
| 代理知道 PNG 路径，却说不出画面内容 | 客户端只传回了文字，或模型不能看图 | 让支持视觉的模型直接打开 PNG，或按[接入指南](docs/integrations.md)配置能回传图片的客户端。 |
| 没有配置 MCP，能画图吗？ | 客户端没有接入画板服务 | 可以直接使用命令行。可选的 `pixelpad_mcp.py` 通过标准输入输出通信，不监听网络端口；渲染图片仍需 Pillow。 |

## 参与项目

如果你发现工具错误，可以在仓库提 Issue，附上复现步骤、运行环境和最小画布。反馈画面问题时，原尺寸 PNG 和修改前后的对照图比单张放大截图更有用。

要贡献改动，先 Fork 仓库并新建分支。较大的改动先开 Issue 讨论。提交 Pull Request 时说明改动内容、验证方法和结果。

| 位置 | 用途 |
| --- | --- |
| `skills/draw-pixel-art/` | 可独立复制的 Skill，包含绘画指南、画布核心、渲染器、命令行和 MCP 适配器 |
| `docs/` | [客户端接入](docs/integrations.md)、[作品展示](docs/showcase/README.md)、[评测方案](docs/evaluation.md)和[原理映射](docs/principles-mapping.md) |
| `tests/` | 画布操作、图像导出、跨目录使用和 MCP 协议测试 |

项目无需编译。安装 Pillow 后，在仓库根目录运行测试：

```text
python -B -X utf8 -m unittest discover -s tests -v
```

测试通过时，终端末尾显示 `OK`。自动化测试核对画板行为，作品质量需要另行看图评估。

## 许可与图片来源

Pixel Painter 的代码和随附文档采用 [MIT 许可证](LICENSE)。你可以使用、修改和分发它们，包括用于商业项目。分发副本或实质性部分时，需保留版权声明和许可声明。

参考图片不随项目代码一并授权。猫咪参考图由 AI 生成，苹果和菠萝使用网络参考照片。香蕉参考照片 [Banana-Single](https://commons.wikimedia.org/wiki/File:Banana-Single.jpg) 由 Evan-Amos 拍摄，采用 [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) 许可，展示时等比缩小。CC BY-SA 3.0 仅指这张香蕉参考照片。
