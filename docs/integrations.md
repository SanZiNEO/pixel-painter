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
2. **可选增强方式（本地 stdio MCP，图像直返）**：
   - 若宿主支持 MCP 工具结果中的 `ImageContent`（`type: "image"`, `mimeType: "image/png"`），可注册 `skills/draw-pixel-art/scripts/pixelpad_mcp.py`。
   - 该脚本仅用 Python 标准库 + Pillow + 共享核心 `pixelpad_core.py` / `pixelpad_render.py`，**无需安装 MCP SDK**，**不开启任何网络端口**。
   - 一次 `pixelpad_paint` 批量落笔即可同时返回简短摘要与单张紧凑 PNG 图像。

### 可选 MCP 配置示例（通用 JSON 片段，按客户端配置格式调整）

```json
{
  "mcpServers": {
    "pixelpad": {
      "command": "python",
      "args": ["-X", "utf8", "/绝对路径/draw-pixel-art/scripts/pixelpad_mcp.py"]
    }
  }
}
```

**关于 MCP 验证边界**：本地子进程测试已验证 `initialize` → `tools/list` → `pixelpad_open` → `pixelpad_paint`（返回可解码且逐像素精确的 PNG `ImageContent`）→ `pixelpad_meta` → `pixelpad_view`（含语义图与按对象局部编号图）→ `pixelpad_undo` → `pixelpad_export` 的协议层链路；但各具体客户端（如豆包 Work、DeepSeek 1214 集成环境、Gemini CLI、Claude Code、Codex）是否自动把 MCP `ImageContent` 注入视觉模型上下文，仍需在对应宿主中实测确认。
