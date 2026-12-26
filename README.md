# Pixel Painter

Pixel Painter 是一个面向不同大语言模型与 AI 代理的逐格像素画创作系统。项目提供符合开放 [Agent Skills 规范](https://agentskills.io/specification) 的独立技能包 **`draw-pixel-art`**（逐格绘制像素画），以及原生支持语义对象与视觉反馈的像素画板工具 **PixelPad**（统一画布格式 `pixelpad/2`）。

**核心分工**：模型亲自观察参考图、规划构图摆盘、组织大/中/微三层结构与语义部件、决定颜色与明暗、审视预览并精准修正；PixelPad 只负责忠实执行逐格与语义选区操作、维护版本与撤销、并自动刷新最新视觉预览，**绝不自动采样、像素化或量化参考图**。

## 核心特性

- **开放且自包含的 Agent Skill（`skills/draw-pixel-art/`）**：完整复制单个目录到任意可读路径（支持空格与中文路径）即可独立使用，不依赖仓库其余文件、特定客户端、固定工作目录或 MCP。
- **渐进式绘画知识体系**：入口轻量，按阶段加载构图准备与四轮方法，按症状加载四个深度专题（尺寸与大中小层次 / 形体概括与夸张 / 材质与重复纹理 / 审美诊断与修改）；每一轮共享完整的“绘制 → 观察 → 诊断 → 精准修改 → 对比 → 保留或撤销”闭环。
- **原生语义画布（`pixelpad/2`）**：权威画布 JSON 统一维护基础像素、调色板、可选语义对象树与像素归属、以及精炼设计记忆（目标、阶段、必留项、结构关系与待办）。简单任务可零负担不使用语义标注；中大画布可直接在绘制时建立对象归属，支持按对象局部聚焦编号、原子平移、局部换色与跨会话/跨模型接续。
- **实时可见反馈与清晰数据边界**：权威画布（`<名>.json`）、临时工作历史与自动预览（`_pixelpad/<画布名>/`）、冻结正式导出（`export`）三者分离；每次有效改动自动刷新 1× 原尺寸、干净放大图、纯透明灰白棋盘格（严格不污染不透明主体色）以及必要时的前后对比与局部聚焦编号图。
- **独立 CLI + 可选零依赖本地 stdio MCP**：CLI 零额外依赖（Python 3.10+，出图需 Pillow 10.1+）；附带标准库实现的 `pixelpad_mcp.py`，支持兼容宿主直接接收 `ImageContent` PNG 图像反馈，不监听网络端口。

## 快速开始（不安装即可使用）

### 环境要求

- 具备**读取本地文件**和**运行本地命令**能力的代理（纯网页对话窗不等同于本地 CLI 代理）。
- **Python 3.10+**；自动预览与导出 PNG 需为代理实际调用的 Python 安装 **Pillow 10.1+**（纯 JSON 工作流可用 `--no-preview` 或 `PIXELPAD_NO_PREVIEW=1`）：

```sh
python -m pip install "Pillow>=10.1"
```

- 按参考图创作与自审时，模型必须具备**直接看图**能力。

### 通用中性入口（不依赖任何特定客户端）

将 `skills/draw-pixel-art/` 放在项目内或任意可读路径，直接向代理发出请求：

> 请读取 `skills/draw-pixel-art/SKILL.md`，按其中的构图、分轮循环与 PixelPad 流程，参考我提供的图片逐格绘制一张 32×32 透明底像素画。每完成一组有效落笔后查看自动生成的预览图并按需修正，最后保留可编辑画布并导出成品 PNG。

不同客户端（Gemini CLI / Claude Code / Codex / VS Code / 手动方式）的安装目录与可选 MCP 配置见 [客户端安装与适配说明](docs/integrations.md)。

## 渐进式绘画知识体系

| 文档 | 何时加载 | 解决的核心问题 |
| --- | --- | --- |
| [SKILL.md](skills/draw-pixel-art/SKILL.md) | 入口必读 | 视觉与工具边界、轮内循环、阶段与症状路由、跨会话恢复与交付标准 |
| [00 · 构图与摆盘](skills/draw-pixel-art/references/00-composition.md) | 动笔前 | 用途、显示尺寸、主焦点、视角与补形边界、疏密与设计记忆 |
| [01 · 基础绘制](skills/draw-pixel-art/references/01-foundation.md) | 第一轮 | 先大型轮廓与负形，再立中型结构（分组、叠压、连接、厚度、重复实体与 `obj` 归属） |
| [02 · 光影与色彩](skills/draw-pixel-art/references/02-color.md) | 第二轮 | 锁形下先分整组亮暗，再落接触影、宽到窄调色、色相偏移与局部纹理 |
| [03 · 综合诊断与精修](skills/draw-pixel-art/references/03-refine.md) | 第三轮 | 先诊断再改；优先误读与中层关系，再形体材质，最后微细节清理 |
| [04 · 可选描边](skills/draw-pixel-art/references/04-outline.md) | 按需第四轮 | 背景吞边或风格需要时测试分部深色边、选择性彩边或外轮廓 |
| [专题 · 尺寸与大中小层次](skills/draw-pixel-art/references/topic-scale-and-structure.md) | 32/64/128 或非方形 | 区分大/中/微三层结构，解决大图跳过中层直接堆微细节 |
| [专题 · 形体概括与夸张](skills/draw-pixel-art/references/topic-form-and-exaggeration.md) | 挤糊/误读/手眼 | 必读特征预算、拆形减法夸张、手眼符号化、间距与切线 |
| [专题 · 材质与重复纹理](skills/draw-pixel-art/references/topic-materials.md) | 材质/纹样/地块 | 六类材质光影规律、实体与纹理区分、3×3 无缝地块去机械节律 |
| [专题 · 审美诊断与修改](skills/draw-pixel-art/references/topic-diagnosis.md) | 发平/脏碎/条带/AA | 六大诊断维度、九种检查法、症状→最小处方与停止纪律 |
| [PixelPad 画板操作](skills/draw-pixel-art/references/pixelpad.md) | 操作画板时 | 统一 CLI、语义选区与对象操作、自动预览目录、审稿板与可选 MCP |

## 最短可运行示例（PixelPad CLI）

以下命令演示创建画布、写入设计记忆、按语义对象批量落笔、按对象查看局部全局编号与语义归属、用语义选区局部换色与平移、分叉锁形、导出成品及生成人类审稿板：

```sh
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" create "work/demo.json" --size 32x32 --palette "1=#C97A34;2=#F4C44E;3=#D6382E;4=#4D9832" --goal "32x32 切片示例"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" design "work/demo.json" --must-keep "罗勒叶压住番茄" --relations "leaf_1 压在 tomato 之上"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" paint "work/demo.json" --do "obj crust role=support" "rect 4 4 4 20 1" "obj cheese role=support" "rect 8 6 16 14 2" "obj tomato role=hero z=2" "rect 12 9 6 6 3" "obj leaf_1 role=hero z=3" "rect 15 11 5 4 4"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" inspect "work/demo.json"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" view "work/demo.json" "work/demo-semantic.png" --mode semantic
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" view "work/demo.json" "work/demo-leaf.png" --mode numbered --obj leaf_1
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" paint "work/demo.json" --do "colors 5=#76C442" "replace obj:leaf_1 4 5" "move leaf_1 -1 1"
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" branch "work/demo.json" "work/02-color.json" --lock-shape --stage color --export
python -X utf8 "skills/draw-pixel-art/scripts/pixelpad.py" board "work/review.png" "work/demo.json" "work/02-color.json" --labels "基础稿,上色起点" --recommend 2
```

- 每次有效改动自动刷新 `work/_pixelpad/demo/` 下的最新工作预览（1×、干净放大、纯透明棋盘格、前后对比与局部聚焦）。
- 简单任务可省略所有 `obj ...` 指令，直接用 `row`、`col`、`rect`、`px`、`fill` 逐格绘制。

## 作品展示与评测

新版架构完成后的新模型对照作品将在真实重测后归档展示；现阶段提供完整可复现的触发测试集、绘画质量对照评测流程与人工双盲评分表，见 [触发评估与绘画质量对照测试方案](docs/evaluation.md)。

## 仓库结构

```text
skills/draw-pixel-art/          独立可复制的开放 Agent Skill 核心包
  ├── SKILL.md
  ├── references/               构图、四轮详文、四个深度专题与 PixelPad 操作文档
  └── scripts/
      ├── pixelpad_core.py      pixelpad/2 数据模型、语义对象、操作引擎与撤销历史
      ├── pixelpad_render.py    多视图渲染、纯透明棋盘格、语义图、审稿板与自动预览
      ├── pixelpad.py           独立跨平台 CLI 入口
      └── pixelpad_mcp.py       可选零依赖本地 stdio MCP 图像回传适配器
docs/
  ├── integrations.md           客户端安装目录、视觉反馈模式与可选 MCP 配置
  ├── integrations/codex/       可选 Codex UI 元数据示例（非核心依赖）
  ├── evaluation.md             触发评估与绘画质量对照测试方案
  ├── principles-mapping.md     原理来源映射与设计核对（维护用）
  └── assets/references/        共用的测试参考照片
tests/                          自动化功能、语义一致性、跨路径可移植性与 MCP 协议测试
```

仓库目前尚未指定许可证。
