# 客户端安装与适配说明

`skills/draw-pixel-art/` 遵循开放 [Agent Skills 规范](https://agentskills.io/specification)，核心目录不绑定任何单一厂商。所有客户端专用的目录位置、可选元数据和 MCP 配置均与通用核心分离。

## 一、通用免安装用法（任意具备文件读取与命令执行能力的代理）

即使你的代理不原生支持 Agent Skills 自动发现，也可以直接使用：

1. 将 `skills/draw-pixel-art/` 整个目录放在当前项目或任意可读位置（支持含空格或中文的路径）。
2. 在对话中提供参考图（或文字设定），并说明：
   > 请读取 `<路径>/draw-pixel-art/SKILL.md`，按其中的流程和自带的 `scripts/pixelpad.py` 完成逐格像素画创作，把画布与预览输出到 `./work/`。

> **注意**：纯网页聊天界面（无法读写本地文件或运行 Python 命令）不等同于本地 CLI 代理；若模型没有看图能力，只能完成明确格号/对象编辑与导出，必须交由人类审图。

## 二、常见客户端目录与验证状态

下表严格区分**规范格式兼容**与**本机实测状态**，不做未经验证的宿主承诺：

| 客户端 | 推荐安装位置（二选一） | 触发 / 调用方式 | 状态说明 |
| --- | --- | --- | --- |
| **Gemini CLI** | 项目 `.agents/skills/draw-pixel-art/` 或 `.gemini/skills/draw-pixel-art/`；全局 `~/.agents/skills/draw-pixel-art/` 或 `~/.gemini/skills/draw-pixel-art/` | 按描述自动激活或按客户端方式引用 | **按官方文档格式兼容**（待真实 Gemini CLI 会话实测） |
| **Claude Code** | 项目 `.claude/skills/draw-pixel-art/`；全局 `~/.claude/skills/draw-pixel-art/` | 自动匹配或 `/draw-pixel-art` | **按官方文档格式兼容**（待真实 Claude Code 会话实测） |
| **Codex** | 项目 `.agents/skills/draw-pixel-art/`；全局 `~/.agents/skills/draw-pixel-art/` | 自动匹配或 `$draw-pixel-art` | **按官方文档格式兼容**（待真实 Codex 会话实测）；可选复制 `docs/integrations/codex/openai.yaml` 至技能目录内 `agents/openai.yaml`，核心功能完全不依赖它 |
| **VS Code（Agent Skills）** | 项目 `.github/skills/draw-pixel-art/` 或 `.agents/skills/draw-pixel-art/`；全局 `~/.copilot/skills/draw-pixel-art/` 或 `~/.agents/skills/draw-pixel-art/` | 自动匹配或在 Chat Customizations 中启用 | **按官方文档格式兼容**（待真实 VS Code 会话实测） |
| **其他代理 / 手动读取** | 任意可读目录 | 直接要求读取 `SKILL.md` | **已通过独立临时路径（含空格与中文）全新进程 CLI 全链路实测** |

### 复制安装命令示例

**macOS / Linux（以 `~/.agents/skills` 为例，按需替换为目标客户端目录）：**
```sh
mkdir -p "$HOME/.agents/skills"
cp -R "./skills/draw-pixel-art" "$HOME/.agents/skills/draw-pixel-art"
```

**Windows PowerShell（以 `$HOME/.agents/skills` 为例）：**
```powershell
$skillRoot = Join-Path $HOME '.agents/skills'
New-Item -ItemType Directory -Force -Path $skillRoot | Out-Null
Copy-Item -Recurse -Force -Path './skills/draw-pixel-art' -Destination (Join-Path $skillRoot 'draw-pixel-art')
```

> 请完整复制整个 `draw-pixel-art` 目录（包含 `SKILL.md`、`references/` 与 `scripts/`），不要只复制 `SKILL.md`。

## 三、视觉反馈的两种工作方式

PixelPad 明确区分“**自动生成了最新预览 PNG**”和“**模型真正看到了图片**”：

1. **默认方式（纯 CLI，零额外配置，通用性最高）**：
   - 每次有效落笔后，PixelPad 自动更新 `<画布目录>/_pixelpad/<画布名>/latest-clean.png`、`latest-native.png`、`latest-checker.png` 及必要时的 `latest-compare.png`、`latest-focus.png`，并在终端输出 `[visual] Inspect updated preview image...`。
   - 模型需调用宿主自带的看图工具/文件读取能力打开最新 PNG 完成视觉诊断。
2. **可选增强方式（本地 stdio MCP，结构化 JSON + 图像直返）**：
   - 若宿主支持 MCP 工具结果中的 `ImageContent`（`type: "image"`, `mimeType: "image/png"`），可注册 `skills/draw-pixel-art/scripts/pixelpad_mcp.py`。
   - 该脚本仅用 Python 标准库 + Pillow + 共享核心 `pixelpad_core.py` / `pixelpad_render.py` + JSON 适配模块 `pixelpad_ops.py`，**无需安装 MCP SDK**，MCP stdio 本身不监听网络端口；默认启用的本地 HTML 工作台只由 Node 内置模块绑定 `127.0.0.1` 临时端口（`PIXELPAD_WORKBENCH=0` 可完全关闭）。
   - `pixelpad_paint` 推荐直接发送结构化 `ops` 对象批次（同一批建层/选层、跨层修改、按层移动/调序/隐藏/锁定、像素/连续段/矩形/填色/擦除、调色板与对象），旧字符串 `strokes` 继续兼容；一次调用一次原子保存、一个历史节点，可传 `expected_rev` 拒绝陈旧提交。
   - 默认只返回至多一张紧凑 PNG `ImageContent`：`preview_mode` 可设 `checker` / `clean` / `none`，`preview_region=[x,y,w,h]` 只返回局部裁剪，需完整画面时显式调用 `pixelpad_view`。
   - 工具完整速查见 `skills/draw-pixel-art/references/pixelpad.md` 第六节（可独立查阅，无需通读绘画长文）。

**工作根与归档**：MCP 的所有文件参数（`canvas`、`destination`、`against`）解析后必须位于工作根内，拒绝越界路径；工作根由 `PIXELPAD_MCP_ROOT` 指定，未设置时为 MCP 进程当前工作目录（相对路径按工作根解析，**不是**按客户端会话目录解析）。若设置 `PIXELPAD_ARCHIVE_DIR`，由 `pixelpad_core` 在提交时写入不可变归档记录（归档键含画布解析路径哈希，不同项目的同名画布不会互相覆盖）；MCP 不额外访问工具外文件。

**固定 cwd 托管与多项目隔离**：一个 MCP 进程只绑定一个工作根。若客户端以固定 cwd 托管多个项目，不要依赖默认启动目录，也不要使用磁盘根或用户主目录作为工作根：为每个项目分别配置 `PIXELPAD_MCP_ROOT`（推荐指向该项目的独立 `work/` 目录，或项目目录本身），并在客户端配成两个独立 MCP 条目（例如 `pixelpad-elf64-fern` 与 `pixelpad-elf64-mist`），或切换项目时分两次绑定工作根。这样不同项目即使使用完全相同的相对画布名（如 `01-base.json` 或 `work/01-base.json`），画布、导出 PNG、`_pixelpad/<stem>/history.json` 与预览也会随各自画布目录隔离。若客户端只能配置一个全局条目，则必须把工作根设为只包含这两个项目子目录的较窄公共父目录，并在每次调用中始终传带项目前缀的路径（`elf64-fern/...` 与 `elf64-mist/...`），不能使用裸 `work/...` 相对路径。

### 可选 MCP 配置示例（通用 JSON 片段，按客户端配置格式调整）

```json
{
  "mcpServers": {
    "pixelpad": {
      "command": "python",
      "args": ["-X", "utf8", "/绝对路径/draw-pixel-art/scripts/pixelpad_mcp.py"],
      "env": {
        "PIXELPAD_MCP_ROOT": "/绝对路径/工作根"
      }
    }
  }
}
```

> `command` 需指向 Python 3.10+ 且已安装 Pillow 10.1+ 的解释器（否则返回文本状态但无法生成预览/导出图片）。

### Codex 工程级临时接入（不改用户全局配置）

Codex 支持在受信任项目的 `.codex/config.toml` 中配置项目级 MCP（不同 Codex 版本字段以本机 `codex mcp --help` 为准；也可用 `codex mcp add pixelpad -- <python> -X utf8 <脚本路径>`，但那条命令会写入用户级配置，临时接入优先用项目级文件）：

```toml
[mcp_servers.pixelpad]
command = "/绝对路径/python"
args = ["-X", "utf8", "/绝对路径/draw-pixel-art/scripts/pixelpad_mcp.py"]

[mcp_servers.pixelpad.env]
PIXELPAD_MCP_ROOT = "/绝对路径/工作根"
```

配置后从项目根重启 Codex 会话，`tools/list` 应出现 7 个 `pixelpad_*` 工具；任务工作目录与画布放在 `PIXELPAD_MCP_ROOT` 内。

### 共享 HTML 实时工作台（内置于 MCP，默认开启）

- 当前 MCP 服务周期首次成功创建画板（`pixelpad_open action="create"` 或创建新画布的分支）时，MCP 会在后台拉起仅监听 `127.0.0.1` 临时端口的轻量事件桥，并用系统默认浏览器自动打开公用只读 HTML 工作台一次；同一 `PIXELPAD_MCP_ROOT` 下同时在线的多个 MCP 进程共享同一工作台（按解析后的画布路径区分，同名但不同相对路径不会混淆），之后新建画板只追加卡片，不再反复弹窗。初始化、`tools/list`、只读检查、打开旧画布或失败操作不会弹窗也不会收录卡片；本周期只记录本次 MCP 服务启动后新建的画板，不扫描历史目录。任一 MCP 进程退出不影响其他进程与已有卡片，最后一个进程离开后释放事件流、端口与 Node 子进程，下一轮服务从空工作台开始。
- 界面、渲染与实时汇聚全部使用本地 HTML/CSS/原生 JS（无 CDN、无前端依赖、不新增或改变 MCP 工具/schema/回复，不污染 stdio）；页面按画板数量与窗口宽度自动布局，卡片只显示中性编号、尺寸、真实修订号与更新时间（不显示路径、文件名或分组），支持棋盘格/浅底/深底、适配与 1:1 最近邻显示。成功的 `pixelpad_paint`、`pixelpad_undo`、影响画面的 `pixelpad_meta` 与图层显隐等提交均主动经 SSE 推送提交后的完整最新画面；无变化、`dry_run` 或失败不推送新帧，断开重连会收到当前周期完整状态。
- 事件桥只用本机 Node.js 内置模块（`tests` 环境本机已安装 `node`；无需 npm 安装）。Node 缺失、事件桥异常、浏览器关闭或无桌面时，MCP 工具操作仍正常完成。环境变量：`PIXELPAD_WORKBENCH=0` 完全关闭工作台；`PIXELPAD_WORKBENCH_OPEN=0` 仅关闭自动打开浏览器（自动化测试默认关闭）；`PIXELPAD_WORKBENCH_NODE` 可指定 Node 可执行文件。
- 访问边界：仅绑定本机回环，提供固定静态资源白名单、SSE 状态流与带令牌的 MCP 快照发布/租约接口，不提供目录、任意路径、编辑或外网接口；浏览器只读令牌与 MCP 发布令牌分离，页面不能写画布、不会反调 MCP。画面与元数据只保存在事件桥进程内存中，不通过 MCP/stdio 发送给模型。**限制说明**：这不是对同机同用户进程的强安全隔离——本机任意能读取临时目录注册信息并访问回环端口的程序仍可能看到工作台数据；令牌用于避免网页误写/跨源读取与无关进程误推送，不宣称“同机绝对不可见”。
- 生效方式：实现位于 `skills/draw-pixel-art/scripts/pixelpad_mcp.py` 与同目录 `pixelpad_workbench/`（`server.js`、`index.html`、`workbench.css`、`workbench.js`）；现有用户下次启动或重启 MCP 进程即自动生效，无需改 Codex/Magpie 配置或手动起服务。测试见 `tests/test_pixelpad_workbench.py`（仅使用独立临时根与合成小图；无头浏览器使用临时 profile 并自动清理，不弹真实浏览器页）。

**关于 MCP 验证边界**：离线测试 `tests/test_pixelpad_mcp_ops.py` 已在本地 uv 独立 Python 环境中用真实子进程验证 `initialize` → `tools/list` → 结构化 `ops` 同批编辑两层 → 按层移动/露底 → 调序/隐藏/显示/锁定 → `expected_rev` 拒绝陈旧与错误原子回滚 → 进程重启恢复 → `preview_mode=none` / `preview_region` 局部预览 → 原尺寸与整数倍导出，以及 `strokes` 兼容链路和工作根越界拒绝；`tests/test_pixelpad_workbench.py` 覆盖首次成功创建自动打开一次（测试替身记录 URL）、多进程同根汇聚与同名异路径隔离、实时更新/撤销/无变化不推送、重连恢复、关闭与重启隔离、失败钝化以及无头浏览器布局/像素/截图与只读令牌校验；旧测试 `tests/test_pixelpad.py` 覆盖既有 CLI 与 MCP 基础协议。各具体客户端（豆包 Work、DeepSeek 1214 集成环境、Gemini CLI、Claude Code、Codex）是否自动把 MCP `ImageContent` 注入视觉模型上下文，仍需在对应宿主中实测确认；本机未实测 Codex 工程级配置。
