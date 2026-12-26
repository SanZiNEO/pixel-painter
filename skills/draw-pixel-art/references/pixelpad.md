# 画板操作

画板是一个**索引色、逐格、不透明**的网格。透明永远是色号 `0`；其他色号对应调色板中的 `#RRGGBB`。坐标和格子编号从 `1` 开始，原点在左上角。格子按行优先编号：

```text
ID = (y - 1) × 画布宽度 + x
```

16×16 的编号是 1–256：第一行 1–16，第二行 17–32，最后一行 241–256。128×128 是 1–16384。编号图中显示的是 ID，不是色号；修改前用 `get` 读出该格当前色号，修改后用无编号预览检查。

工具路径是本 Skill 的 `scripts/pixelpad.py`。使用带 Pillow 10.1+ 的 Python 3.10+。以下以 PowerShell 为例，在项目根目录执行一次路径解析，之后在独立绘画目录用 `pad`。如果 Skill 安装在其他位置，将第一行改为脚本的实际路径。也可将 `pad` 直接替换为 `python "脚本完整路径"`。

```powershell
$pixelpad = (Resolve-Path './skills/pixel-painter/scripts/pixelpad.py').Path
function pad { python -X utf8 $pixelpad @args }
pad --help
```

## 建立和分叉

```powershell
pad new 01-base.json --size 16x16 --palette "1=#4A2018;2=#D37A16;3=#FFD54B"
```

`new` 建透明画布，宽和高分别可选 1–128，调色板从 1 开始连续添加，最高 255。下面各段是独立的笔法示例，先在基础画布上画出主体再分叉。不要锁住空白画布。

一个节点应当只由当前阶段负责。进入下一轮先分叉，不直接覆盖旧 JSON。画板保存最近 20 次编辑，可用 `undo` 回退。

## 精准落笔

### 逐格坐标

```powershell
pad px 01-base.json 8 5 2
```

参数是 `x y 色号`，即第 8 列、第 5 行改为色号 2。

### 按编号选择格子

```powershell
pad fill 01-base.json "136" 2
pad fill 01-base.json "1,3" 2
pad fill 01-base.json "1~3,9,12~17" 2
```

依次示范单格、离散格、混合选区。`1,3` 是第 1 和第 3 格，不是坐标。`1~3` 含两端，`12~17` 会跨行，矩形区域请用 `rect`。清除格子用色号 `0`。编号选择是人工决策的落点，不是让脚本自动算轮廓。

### 连续行和列

```powershell
pad row 01-base.json 5 3 1 2*4 3 0
pad col 01-base.json 8 5 2 2 3*3 0
```

`row` 的格式是 `行 列起点 色号...`，`col` 的格式是 `列 行起点 色号...`。`2*4` 表示连续四格色号 2。这样可以一次画干净的大色块，又保留每一格的明确落点。

### 矩形、色板和可回退批次

```powershell
pad rect 01-base.json 4 6 3 5 2
pad colors 01-base.json "4=#F2A52B;5=#FFF0A3"
pad batch 01-base.json strokes.txt --dry-run
pad batch 01-base.json strokes.txt
pad undo 01-base.json 1
```

`rect` 是 `x y 宽 高 色号`，只适合你已经决定整个矩形同色的情况。`colors` 可以新增下一个连续色号或替换已有色号；改色板会影响所有使用该色号的格，替换前先确认它没有承担不该一起变色的部件。`batch` 每行一条 `fill`、`px`、`row`、`col`、`rect` 或 `colors` 命令，整批算一个可回退编辑；先用 `--dry-run` 检查更稳妥。

`strokes.txt` 只写手选的笔画，不写画布名、引号或注释。先后笔画重叠时以后者为准。文件为 UTF-8，或用 `batch 01-base.json -` 从标准输入发送整段。任一行非法，整批都不落盘。

```text
row 5 3 1 2*4 3
row 6 2 1 2*5 3 1
fill 84~85,88 3
```

## 保留节点

```powershell
pad export 01-base.json
pad fork 01-base.json 02-color.json --lock-shape
```

`fork` 复制当前画布，重置副本的撤销历史，不修改来源，不覆盖同名画布。`--lock-shape` 只允许改变已有不透明格的色号，不允许把透明格变成主体或把主体擦成透明。它不限制内部部件的位置，仍需人工核对。需要改轮廓时，从选中的节点重新 `fork`，省略锁形参数。旧版 `pixelpad` 的透明底索引 JSON 可以用 `fork` 接入，不要直接编辑旧档。

## 检查和导出

```powershell
pad info 02-color.json
pad get 02-color.json "1,9,136,255~256"
pad view 02-color.json check.png --bg "#FFFFFF" --scale 16
pad view 02-color.json numbered.png --numbered
pad view 02-color.json detail.png --numbered --region 7 6 7 6
pad view 02-color.json gray.png --gray --bg "#FFFFFF" --scale 16
pad view 02-color.json silhouette.png --silhouette --bg "#FFFFFF" --scale 16
pad export 02-color.json --numbered
```

- `info` 显示调色板、用量、画布是否锁形和可回退层数。
- `get` 显示编号、坐标、色号和十六进制色，适合人类指定局部修复。
- `view` 不改变画布。`--region X Y WIDTH HEIGHT` 只显示局部，但格号始终对应整张图。编号模式默认整图，自动决定倍率，不再传 `--scale`。大画布先看干净缩略图，确认区域再按 8–16 格分块读编号，避免整张大图被缩得看不清。编号图不进成品。
- `gray` 检查明度分组；`silhouette` 检查剪影；放大使用整数最近邻，不把预览当成新画布。
- `export` 生成原尺寸 `<节点>.png`、默认整数倍 `<节点>-16x.png` 和（若指定）`<节点>-numbered.png`。默认不填背景时保留透明；编号图透明格显示棋盘格。需要白底成品再加 `--bg "#FFFFFF"`。重新导出会更新同名预览；临时检查其他底色用 `view` 另取文件名。

交付前必须同时看：原尺寸图、无编号放大图、剪影图、必要时灰度图。任何编号或辅助线都不能写入交付 PNG。
