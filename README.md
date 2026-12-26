# Pixel Painter

Pixel Painter 是一个面向不同大语言模型与 AI 代理的逐格像素画创作项目。项目提供符合开放 [Agent Skills 规范](https://agentskills.io/specification) 的通用技能包 **`draw-pixel-art`**（逐格绘制像素画）以及配套画板工具 **PixelPad**。

**核心分工**：模型亲自观察参考图、规划构图摆盘、决定大/中/微三层色块与配色、审视预览并精准修正；PixelPad 只负责忠实执行逐格操作、版本管理与自动生成可见工作预览，**绝不自动采样、像素化或量化参考图**。

## 作品展示

### DeepSeek V4.1 Flash 1214（历史基线样例）

以下 16×16 像素稿均由 **DeepSeek V4.1 Flash 1214** 逐格绘制。苹果是早期版本样例，仅保留参考图与成品；菠萝和橙子保留了基础、上色和精修三个节点（菠萝从上色到精修微调 14/94 格，橙子微调 3/118 格，均未改变剪影）。

![菠萝、苹果和橙子的参考照片与 DeepSeek V4.1 Flash 1214 逐格绘制的 16×16 成品](docs/assets/deepseek-v4.1-flash-1214/comparison.png)

| 样例 | 可编辑画布（`pixel-painter/1`） |
| --- | --- |
| 菠萝 | [初稿](examples/deepseek-v4.1-flash-1214/pineapple/first.json) · [基础](examples/deepseek-v4.1-flash-1214/pineapple/01-base.json) · [上色](examples/deepseek-v4.1-flash-1214/pineapple/02-color.json) · [精修](examples/deepseek-v4.1-flash-1214/pineapple/03-refine.json) |
| 苹果 | [成品](examples/deepseek-v4.1-flash-1214/apple/final.json) |
| 橙子 | [基础](examples/deepseek-v4.1-flash-1214/orange/01-base.json) · [上色](examples/deepseek-v4.1-flash-1214/orange/02-color.json) · [精修](examples/deepseek-v4.1-flash-1214/orange/03-refine.json) |

<details>
<summary>查看菠萝和橙子的绘制过程</summary>

![DeepSeek V4.1 Flash 1214 绘制菠萝和橙子的三个阶段](docs/assets/deepseek-v4.1-flash-1214/process.png)

</details>

## 快速开始（不安装即可使用）

### 环境要求

- 具备**读取本地文件**和**运行本地命令**能力的代理（纯网页对话窗不等同于本地 CLI 代理）。
- **Python 3.10+**；如需自动预览与导出 PNG，为代理实际调用的 Python 安装 **Pillow 10.1+**（不静默联网安装）：

```sh
python -m pip install "Pillow>=10.1"
```

- 按参考图绘制或自审画面时，所用模型必须具备**直接看图**能力；若环境缺少 Pillow，可用 `--no-preview` 或 `PIXELPAD_NO_PREVIEW=1` 执行纯 JSON 编辑。

### 通用中性入口（不依赖任何特定客户端）

直接复制或指向 `skills/draw-pixel-art/` 整个目录（该目录完全自包含，不依赖仓库其余文件、特定用户路径或 MCP），然后向代理发送：

> 请读取 `skills/draw-pixel-art/SKILL.md`，按其中的构图、分轮循环与 PixelPad 流程，参考我提供的图片绘制一个 32×32 透明底物品图标。每完成一组色块都检查自动生成的预览图，保留可编辑 JSON 阶段稿与导出 PNG。

### 各客户端安装与可选集成

不同代理的 Skill 发现目录、调用方式、旧版 `pixel-painter` 迁移步骤，以及可选零依赖本地 stdio MCP 图像回传配置，见独立文档：

- [客户端安装与适配说明（Gemini CLI / Claude Code / Codex / VS Code / 手动方式 / 可选 MCP）](docs/integrations.md)
- [从旧版 `pixel-painter` 迁移到 `draw-pixel-art`](docs/migration.md)

## 渐进式绘画知识体系

`skills/draw-pixel-art/` 按阶段与症状渐进加载，避免把所有原理一次性塞满上下文，也避免把原则压缩成死口号。

**每轮共享内部循环**：`有意义落笔 → 立即看图（1× 原尺寸 + 干净/棋盘格放大）→ 盲看 + 回看参考诊断 → 单假设精准修改 → 同条件前后对比 → 保留、撤销或分叉`。修改能力贯穿所有阶段，不规定次数，也不默认最后一版最好。

| 文档 | 何时加载 | 核心解决的问题 |
| --- | --- | --- |
| [SKILL.md](skills/draw-pixel-art/SKILL.md) | 入口必读 | 视觉与工具边界、轮内循环、阶段与症状路由、交付标准 |
| [00 · 构图与摆盘](skills/draw-pixel-art/references/00-composition.md) | 动笔前 | 用途、显示尺寸、主焦点、视角与补形边界、占比疏密与连接关系 |
| [01 · 基础绘制](skills/draw-pixel-art/references/01-foundation.md) | 第一轮 | 先大轮廓与负形，再立中层结构（分组、叠压、连接、厚度、重复实体） |
| [02 · 光影与色彩](skills/draw-pixel-art/references/02-color.md) | 第二轮 | 锁形下先定整组受光，再落接触影与转折、宽到窄调色、色相偏移与表面纹理 |
| [03 · 综合诊断与精修](skills/draw-pixel-art/references/03-refine.md) | 第三轮 | 先诊断再改；优先修误读与中层关系，再修形体材质，最后微细节清理 |
| [04 · 可选描边](skills/draw-pixel-art/references/04-outline.md) | 按需第四轮 | 目标背景吞边或风格需要时测试分部深色边、选择性彩边或外轮廓 |
| [专题 · 尺寸与大中小层次](skills/draw-pixel-art/references/topic-scale-and-structure.md) | 32/64/128 或非方形 | 区分大/中/微三层，防止大图跳过中层直接堆微细节 |
| [专题 · 形体概括与夸张](skills/draw-pixel-art/references/topic-form-and-exaggeration.md) | 挤糊/误读/人物手眼 | 必读特征预算、拆形减法夸张、手眼符号化、间距与切线 |
| [专题 · 材质与重复纹理](skills/draw-pixel-art/references/topic-materials.md) | 材质/纹样/无缝地块 | 金属/玻璃/液体/软物/木石光影规律、实体与纹理区分、3×3 地块去机械节律 |
| [专题 · 审美诊断与修改](skills/draw-pixel-art/references/topic-diagnosis.md) | 发平/脏碎/条带/AA | 六大诊断维度、九种检查法、症状→最小处方与停止条件 |
| [PixelPad 画板操作](skills/draw-pixel-art/references/pixelpad.md) | 首次操作画板时 | 跨平台命令、自动预览目录、局部编号、对比、3×3 平铺、人审板与可选 MCP |

## 最短可运行示例（PixelPad CLI）

在仓库根目录（或复制后的任意路径）直接运行以下命令，从菠萝精修稿分叉出锁形副本、查看格号、修色（自动刷新 `_preview/` 中的最新干净稿、原尺寸图、纯透明棋盘格、前后对比与局部聚焦编号图），并导出正式交付与审稿板：

```sh
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" fork "examples/deepseek-v4.1-flash-1214/pineapple/03-refine.json" "work/pineapple.json" --lock-shape
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" get "work/pineapple.json" "119~121,136"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" fill "work/pineapple.json" "119~121,136" 8
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" export "work/pineapple.json" --scale 12 --checker --numbered
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" board "work/pineapple-board.png" "examples/deepseek-v4.1-flash-1214/pineapple/01-base.json" "examples/deepseek-v4.1-flash-1214/pineapple/02-color.json" "work/pineapple.json" --labels "基础稿,上色稿,试改稿" --recommend 3
```

- 每次有效改动后，自动工作预览会更新到 `work/_preview/pineapple/`，且与正式 `export` 文件分离，不会覆盖你冻结的交付稿。
- 纯透明棋盘格（`--checker` 与 `latest-checker.png`）**只在色号 `0` 的透明格显示**，不透明主体像素的颜色保持逐格不变。
- 如果在 Windows 上使用 `py -3` 或虚拟环境，将命令开头的 `python` 替换为实际解释器即可。

## 仓库结构与维护文档

```text
skills/draw-pixel-art/          独立可复制的开放 Agent Skill（入口、方法文档与 PixelPad）
  ├── SKILL.md
  ├── references/               构图、四轮详文、四个深度专题与 PixelPad 文档
  └── scripts/                  pixelpad_core.py / pixelpad.py (CLI) / pixelpad_mcp.py (可选 stdio MCP)
docs/
  ├── integrations.md           各客户端安装说明、能力边界与可选 MCP 配置
  ├── integrations/codex/       可选 Codex UI 元数据示例（非核心依赖）
  ├── migration.md              旧版 pixel-painter 迁移说明
  ├── evaluation.md             触发验证与绘画质量对照测试方案
  ├── principles-mapping.md     原理来源映射与重构核对记录（维护用）
  ├── showcase.md               展示合图维护说明
  ├── assets/                   按模型归档的对比图、过程图与参考照片展示副本
  └── scripts/                  展示图构建脚本（Node/Playwright，非作画依赖）
examples/<模型>/                按模型归档的可编辑 JSON 画布
tests/                          PixelPad 功能、跨路径可移植性与 stdio MCP 协议测试
```

反馈绘制问题时，请在 [Issues](https://github.com/SanZiNEO/pixel-painter/issues) 附上模型版本、提示词、目标尺寸、有权分享的参考图以及最早出现问题的阶段 JSON。

仓库目前尚未指定许可证。
