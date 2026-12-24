# Pixel Painter

Pixel Painter 是一个面向 AI 代理的实验性 Skill，用于逐格绘制像素图标、游戏物品贴图和小型精灵图。模型根据参考图或文字决定要保留的形状、留白和颜色，PixelPad 只执行填格和导出，不自动采样或像素化参考图。你可以分轮审稿，也可以按格号要求局部修改。

## 作品展示

### DeepSeek V4.1 Flash 1214

以下 16×16 像素稿均由 **DeepSeek V4.1 Flash 1214** 逐格绘制。苹果是早期版本的样例，仅展示参考图和成品；菠萝和橙子使用通用 Skill，保留了基础、上色和精修三个节点。

![菠萝、苹果和橙子的参考照片与 DeepSeek V4.1 Flash 1214 逐格绘制的 16×16 成品](docs/assets/deepseek-v4.1-flash-1214/comparison.png)

菠萝给叶尖之间留出空隙，只用接近果皮底色的颜色暗示鳞眼；橙子先用连续的明暗色块画出体积，不逐点复刻果皮纹理。

| 样例 | 可编辑画布 |
| --- | --- |
| 菠萝 | [初稿](examples/deepseek-v4.1-flash-1214/pineapple/first.json) · [基础](examples/deepseek-v4.1-flash-1214/pineapple/01-base.json) · [上色](examples/deepseek-v4.1-flash-1214/pineapple/02-color.json) · [精修](examples/deepseek-v4.1-flash-1214/pineapple/03-refine.json) |
| 苹果 | [成品](examples/deepseek-v4.1-flash-1214/apple/final.json) |
| 橙子 | [基础](examples/deepseek-v4.1-flash-1214/orange/01-base.json) · [上色](examples/deepseek-v4.1-flash-1214/orange/02-color.json) · [精修](examples/deepseek-v4.1-flash-1214/orange/03-refine.json) |

<details>
<summary>查看菠萝和橙子的绘制过程</summary>

![DeepSeek V4.1 Flash 1214 绘制菠萝和橙子的三个阶段](docs/assets/deepseek-v4.1-flash-1214/process.png)

</details>

## 快速开始

你需要能读取本地文件和运行命令的代理，以及 Python 3.10 或更高版本。如果按参考图绘制，模型必须能直接看图；如果要导出 PNG，为代理实际使用的 Python 安装 Pillow 10.1 或更高版本：

```text
python -m pip install "Pillow>=10.1"
```

**不安装也能试用。** 在仓库里让代理读取 [SKILL.md](skills/pixel-painter/SKILL.md)，附上参考图，再发出绘制请求。

**安装到 Codex。** 如果要在其他工作区通过 `$pixel-painter` 调用，从仓库根目录运行以下 PowerShell 命令。复制整个目录，不要只复制入口文件。其他客户端请使用各自的 Skill 目录。

```powershell
$skillRoot = Join-Path $HOME '.agents/skills'
New-Item -ItemType Directory -Force -Path $skillRoot | Out-Null
Copy-Item -Recurse -Path './skills/pixel-painter' -Destination $skillRoot
```

安装后，附上一张主体明确的照片并试试这条请求：

> 用 `$pixel-painter` 参考这张照片画一个 16×16 的透明底物品图标。先给我看基础稿和上色稿，保留可编辑画布，并给一张带格号的预览。

你会拿到可以继续编辑的阶段 JSON、原尺寸 PNG 和整数倍预览。编号图用于定位，不会把格号画进成品。画布宽高可分别设为 1–128 像素；未指定尺寸的小物品默认用 16×16 透明底。

## 绘制流程

| 轮次 | 先解决什么 | 用什么判断 |
| --- | --- | --- |
| [基础绘制](skills/pixel-painter/references/01-foundation.md) | 先做轮廓、比例和留白，把能区分主体的特征留出来。 | 不看照片，原尺寸下能不能认出它？ |
| [上色](skills/pixel-painter/references/02-color.md) | 保留基础稿的轮廓和透明区域，先归纳大亮暗面，再挑少量冷暖变化和高光。 | 先看见体积，还是先看见零碎亮点？ |
| [精修](skills/pixel-painter/references/03-refine.md) | 只改影响辨认、前后关系或材质的部分。 | 改动在原尺寸下是否有用？没有就保留前一稿。 |
| [可选描边](skills/pixel-painter/references/04-outline.md) | 背景吞边时，先在副本里试用主体色的深色变体。 | 放回实际使用的背景，轮廓是否更清楚？ |

参考图要拍清你真正想画的对象：要画一根香蕉，优先给单根香蕉的照片，而不是让模型从一整把里猜。若模型只能看到文件名或折叠占位符，换一张能直接显示的预览再画。Skill 不代替审稿：模型可能照搬参考里的重复细节，也可能误判遮挡和明暗。先比较基础稿和上色稿，再决定该删什么、改哪几个格子。

## 试改一份画布

在仓库根目录运行以下命令。先从菠萝精修稿创建锁形副本，再检查格号、给选中的格子换色并导出。这个例子把第 119–121 格和第 136 格改为色号 8，不改变轮廓，也不覆盖示例原稿。

```text
python skills/pixel-painter/scripts/pixelpad.py fork examples/deepseek-v4.1-flash-1214/pineapple/03-refine.json work/pineapple.json --lock-shape
python skills/pixel-painter/scripts/pixelpad.py get work/pineapple.json "119~121,136"
python skills/pixel-painter/scripts/pixelpad.py fill work/pineapple.json "119~121,136" 8
python skills/pixel-painter/scripts/pixelpad.py export work/pineapple.json --scale 12 --numbered
```

输出包括 `work/pineapple.png`（16×16 成品）、`work/pineapple-12x.png`（放大预览）和 `work/pineapple-numbered.png`（编号图）。格号从左上角的 1 开始逐行排列，和色号不是一回事。`fill` 支持单格（`120`）、区间（`119~121`）和离散编号（`120,136`）。如果目标 JSON 已存在，换一个名字再运行 `fork`。更多命令见[画板操作](skills/pixel-painter/references/pixelpad.md)。

## 仓库结构与反馈

```text
skills/pixel-painter/       Skill 入口、分轮方法和 PixelPad
examples/<模型>/            按模型归档的可编辑画布
docs/assets/<模型>/          按模型归档的对比图和过程图
docs/assets/references/     共用的参考照片
docs/scripts/               展示图生成脚本
```

如果要反馈绘制问题，请在 [Issues](https://github.com/SanZiNEO/pixel-painter/issues) 附上模型、提示词、目标尺寸和有权分享的参考图，以及最早出现问题的阶段稿。更新样例时，把可编辑 JSON 按模型放入 `examples/`，并按[展示图维护说明](docs/showcase.md)重建合图；大幅调整绘制流程前，先开 Issue 讨论。

仓库目前尚未指定许可证。
