# PixelPad 画板操作与反馈工作流

PixelPad 是一个**索引色、逐格、100% 不透明**的像素画板。
- 色号 `0` 永远表示透明；色号 `1..255` 对应调色板中的 `#RRGGBB`。
- 坐标 `(x, y)` 和全局格子编号 `ID` 均从 `1` 开始，原点在左上角，按行优先排列：

```text
ID = (y - 1) × 画布宽度 + x
```

例如 16×16 的格号是 `1–256`（第 1 行 `1–16`，第 2 行 `17–32`，第 16 行 `241–256`）；32×24 的格号是 `1–768`；128×128 的格号是 `1–16384`。**编号图里显示的是全局格号 ID，不是色号**；改格前先用 `get` 查清当前色号。

## 一、跨平台定位与调用（无需预设别名）

脚本位于本 Skill 目录下的 `scripts/pixelpad.py`（与 `pixelpad_core.py` 同级）。运行环境需要 Python 3.10+；自动预览和 PNG 导出需要 Pillow 10.1+。

**关键约定**：
- 永远从实际 Skill 路径直接调用脚本，不依赖固定工作目录、用户主目录或预设别名；
- 画布 JSON 与预览文件一律写入独立、可写的任务工作目录（如 `./work/item.json`），绝不写进 Skill 目录；
- 路径包含空格或中文时始终加双引号。

POSIX Shell（macOS / Linux / Git Bash）完整命令形式：
```sh
python3 -X utf8 "/path/to/draw-pixel-art/scripts/pixelpad.py" --help
```

Windows PowerShell 完整命令形式：
```powershell
python -X utf8 "C:\path\to\draw-pixel-art\scripts\pixelpad.py" --help
```

（若系统使用 `py -3` 或虚拟环境中的 Python，替换前面的 `python` / `python3` 即可。下文以 `<PAD>` 简指 `python -X utf8 "<skill-dir>/scripts/pixelpad.py"`。）

## 二、自动预览与“真实看图”纪律

每次提交实际改动（`new`、`fork`、`checkpoint`、`batch`、`px`、`fill`、`row`、`col`、`rect`、`colors`、`undo`）后，PixelPad 自动刷新 `<画布目录>/_preview/<画布名>/` 中的工作预览，并覆盖同名最新文件（不会无限堆积临时图）：

- `latest-native.png`：1× 原尺寸透明 PNG（检验真实显示可读性）。
- `latest-clean.png`：干净的整数倍最近邻放大透明 PNG（无编号、无网格）。
- `latest-checker.png`：经典灰白透明棋盘格预览（**棋盘格仅透过色号 0 的透明区可见，不透明主体像素的 RGB 颜色 100% 保持原样**）。
- `latest-compare.png`：当次改动确实改变了画面像素时自动生成，同倍率同底色并排对照修改前与修改后。
- `latest-focus.png`：当次改动集中在局部区域时自动生成，带周围邻域上下文和**全局格号**，便于紧接着精确微调（大画布不会自动生成超大整图编号）。

**防假反馈规则**：
1. 失败、`--dry-run` 或实际 0 变化时，不会递增修订号（`rN`），不会压入撤销栈，也不会伪造新预览。
2. 改调色板（`colors`）也会自动识别所有用到该色号的受影响区域，并更新 `latest-compare.png` 与 `area`。
3. 如果预览渲染失败（例如缺 Pillow）或传了 `--no-preview`，PixelPad 会**主动清理旧预览图**并在 `state.json` 记录状态，绝不让过期的旧图冒充当前画布。
4. **“命令输出了预览路径”不等于“模型已经看到图”**：在纯文本 CLI 宿主中，看到 `[visual] Inspect updated preview image...` 后，必须调用宿主自己的看图能力打开对应 PNG 检查画面；若宿主无法看图，需明确告知人类由人审图。

无 Pillow 的纯 JSON 工作流可附加 `--no-preview` 或设置环境变量 `PIXELPAD_NO_PREVIEW=1`。

## 三、创建、分叉与阶段节点

```sh
# 新建透明画布（宽高各自 1..128，支持非方形如 32x24）
<PAD> new "work/01-base.json" --size 32x32 --palette "1=#3B2314;2=#D97A2B;3=#F6C65B"

# 分叉进入下一轮（重置副本撤销栈，不改原稿，不覆盖同名文件）
<PAD> fork "work/01-base.json" "work/02-color.json" --lock-shape

# 在工作画布上冻结一个阶段快照（保留当前工作画布的撤销栈；可加 --export 同步导出正式 PNG）
<PAD> checkpoint "work/working.json" "work/02-color.json" --export
```

- `--lock-shape` 只保护透明与不透明的外轮廓掩码，防止误擦或外溢；需要修改剪影、负形或部件位置时，从目标节点不加 `--lock-shape` 重新 `fork`。
- 旧版本 JSON（含 `pixel-painter/1` 或更早兼容格式）可直接用 `fork` 接入新副本，不覆盖原档。

## 四、精准落笔与原子批次

### 单条落笔命令
```sh
<PAD> px "work/01-base.json" 8 5 2                        # 单格坐标 (x, y) 填色号 2
<PAD> fill "work/01-base.json" "119~121,136" 3            # 按全局格号选区（单格/区间/离散混合）
<PAD> row "work/01-base.json" 5 3 1 2*4 3 0               # 第 5 行第 3 列起连续填色（2*4=连续4格色号2）
<PAD> col "work/01-base.json" 8 5 2 2 3*3 0               # 第 8 列第 5 行起向下填色
<PAD> rect "work/01-base.json" 4 6 3 5 2                  # 矩形 (x, y, 宽, 高) 填色号 2
<PAD> colors "work/01-base.json" "4=#F2A52B;5=#FFF0A3"    # 追加或替换调色板色号
```

- `fill` 中 `1,3` 指第 1 格和第 3 格（不是坐标）；`1~3` 含两端；跨行矩形请用 `rect`；擦除为透明请填色号 `0`。
- `colors` 替换已有色号会同步改变所有使用该色号的格子，操作前先用 `info` 确认影响范围。

### 批量原子提交（推荐，减少工具调用且整批一次可撤）
```sh
<PAD> batch "work/01-base.json" "work/strokes.txt" --dry-run
<PAD> batch "work/01-base.json" "work/strokes.txt"
```

也支持通过标准输入传 `-`（`<PAD> batch "work/01-base.json" -`）。`strokes.txt` 为 UTF-8 文本，每行一条 `fill` / `px` / `row` / `col` / `rect` / `colors`（支持 `#` 开头注释行与空行）。**任一行出错整批都不落盘**，成功时只算 1 次撤销记录并只刷新 1 次预览。

```text
# 铺基础大块
colors "1=#3B2314;2=#D97A2B;3=#F6C65B"
row 5 3 1 2*4 3
row 6 2 1 2*5 3 1
fill 84~85,88 3
```

### 撤销、历史与差异核对
```sh
<PAD> history "work/02-color.json"                          # 查看修订号与最近 20 步撤销历史
<PAD> undo "work/02-color.json" 1                           # 回退 1 步并自动刷新预览
<PAD> diff "work/02-color.json" "work/03-refine.json"       # 精确统计两份画布改动格数、区域与 ID
<PAD> compare "work/02-color.json" "work/cmp.png" --diff    # 与上一步撤销状态并排对比（含差异高亮）
<PAD> compare "work/03-refine.json" "work/cmp.png" --against "work/02-color.json" --diff
```

## 五、按需检查视图与正式交付

```sh
<PAD> info "work/02-color.json"                                                     # 调色板用量、版本、锁形与撤销层数
<PAD> get "work/02-color.json" "119~121,136"                                        # 查询格号对应的坐标、色号与十六进制色
<PAD> view "work/02-color.json" "work/check-checker.png" --checker --scale 12       # 纯透明棋盘格放大图
<PAD> view "work/02-color.json" "work/check-bg.png" --bg-pair                       # 白底与深底并排对照
<PAD> view "work/02-color.json" "work/check-gray.png" --gray --bg "#FFFFFF" --scale 12
<PAD> view "work/02-color.json" "work/check-sil.png" --silhouette --bg "#FFFFFF" --scale 12
<PAD> view "work/02-color.json" "work/check-grid.png" --grid --scale 12             # 可选结构辅助网格（不进成品）
<PAD> view "work/02-color.json" "work/detail.png" --numbered --region 7 6 10 10     # 局部全局编号图（不传 --scale）
<PAD> view "work/grass.json" "work/grass-3x3.png" --tile 3 --scale 6                # 3×3 无缝平铺检验
```

- **大画布编号保护**：大于 32×32（超过 1024 格）的画布，直接请求整图 `--numbered` 会提示先用 `--region X Y WIDTH HEIGHT` 分块检查；若确实需要完整大图编号，显式追加 `--full`。
- **正式导出（冻结交付）**：
```sh
<PAD> export "work/03-refine.json"                       # 输出 <名>.png (1×) 与 <名>-<倍率>x.png（<=32默认16x，<=64默认8x，<=128默认4x）
<PAD> export "work/03-refine.json" --checker --numbered  # 额外导出纯透明棋盘格图与编号图
<PAD> export "work/03-refine.json" --bg "#FFFFFF" --scale 12
```
- **面向人类的模块化审稿展示板**：只并排真实存在的阶段稿，绝不虚构缺失阶段（`--ref` 仅作原样粘贴的人类视觉对照，工具从不采样或分析参考图）：
```sh
<PAD> board "work/review-board.png" "work/01-base.json" "work/02-color.json" "work/03-refine.json" --labels "基础稿,上色稿,精修稿" --recommend 3 --title "作品三阶段审稿"
```

所有命令均支持 `--json` 输出结构化结果，便于自动化脚本或调用方解析。

## 六、可选本地 stdio MCP 适配器（高级用法，非必需）

如果当前宿主原生支持 MCP 工具返回图像（`ImageContent`），可直接配置本 Skill 目录下的零依赖本地脚本：

```text
python -X utf8 "<skill-dir>/scripts/pixelpad_mcp.py"
```

- 基于标准库 JSON-RPC 2.0 over stdio，**不监听任何网络端口**，无需安装额外 MCP SDK，与 CLI 共用 `pixelpad_core.py`。
- 提供 `pixelpad_open`、`pixelpad_paint`（整批落笔直接回传单张紧凑 PNG 图像与简短摘要）、`pixelpad_inspect`、`pixelpad_view`、`pixelpad_undo`、`pixelpad_export`。
- 不启用 MCP 时，使用上述 CLI + 宿主看图能力即可完整运行全部绘画流程。
