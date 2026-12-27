# PixelPad 画板操作与语义工作流

PixelPad 是一个**索引色、逐格、100% 不透明、原生支持语义对象、图层与设计记忆**的像素画板：简单单层画布用 `pixelpad/2`，带图层画布用 `pixelpad/3`（`layers` 自底向上保存每层像素与归属；旧 `pixelpad/2` 画布透明兼容，首次引用新层时自动升级）。

- 色号 `0` 永远表示透明；色号 `1..255` 对应调色板中的 `#RRGGBB`。
- 坐标 `(x, y)` 和全局格子编号 `ID` 均从 `1` 开始，原点在左上角，按行优先排列：

```text
ID = (y - 1) × 画布宽度 + x
```

16×16 的格号是 `1–256`；32×24 的格号是 `1–768`；128×128 的格号是 `1–16384`。**编号图显示的是全局格号 ID，不是色号**；改格前先用 `inspect --ids` 查清当前色号与对象归属。

## 一、跨平台定位与调用

脚本位于本 Skill 目录下的 `scripts/pixelpad.py`（同级模块 `pixelpad_core.py`、`pixelpad_render.py`）。需要 Python 3.10+；自动预览和 PNG 导出需要 Pillow 10.1+。

- 永远从实际 Skill 路径直接调用，不依赖预设别名、固定工作目录或特定客户端；
- 画布与预览一律写入独立可写的任务工作目录（如 `./work/item.json`），绝不写入 Skill 目录；
- 路径含空格或中文时始终加双引号。

POSIX Shell（macOS / Linux）：
```sh
python3 -X utf8 "/path/to/draw-pixel-art/scripts/pixelpad.py" --help
```

Windows PowerShell：
```powershell
python -X utf8 "C:\path\to\draw-pixel-art\scripts\pixelpad.py" --help
```

下文用 `<PAD>` 简指 `python -X utf8 "<skill-dir>/scripts/pixelpad.py"`。

## 二、数据边界与自动视觉预览

PixelPad 明确分离四类数据：
1. **权威画布文件（`<名>.json`）**：只存尺寸、调色板、像素网格、可选语义对象与归属网格、结构化设计记忆与当前修订号/锁态。所有边界框、像素数、颜色统计与子节点均动态计算，不重复存储。
2. **工作状态目录（`<画布目录>/_pixelpad/<画布名>/`）**：存放 `history.json`（最近 20 步完整原子撤销快照，按 `rev` 严格校验）与自动刷新的工作预览 PNG（覆盖同名文件，不会无限堆积）。
3. **自动预览文件**：
   - `latest-native.png`：1× 原尺寸透明 PNG；
   - `latest-clean.png`：干净整数倍最近邻放大透明 PNG（无编号、无网格）；
   - `latest-checker.png`：经典灰白透明棋盘格图（**仅透过色号 0 的透明区可见，不透明主体像素 RGB 100% 原样不变**）；
   - `latest-compare.png`：有视觉改动时自动生成，同底色同倍率并排对照前后变化；
   - `latest-focus.png`：改动集中在局部时自动生成，带邻域上下文与全局格号。
4. **正式交付（`export` / `branch --export`）**：冻结输出到画布同级目录，绝不被工作预览覆盖，也绝不混入编号、网格或语义色块。

**防假反馈规则**：
- 失败、`--dry-run` 或实际 0 变化时，不递增修订号（`rN`）、不写撤销记录、不伪造新预览。
- 改调色板（`colors`）也会自动识别实际受影响的可见格子和区域。
- 预览渲染失败（如缺少 Pillow）或传 `--no-preview` / 设置 `PIXELPAD_NO_PREVIEW=1` 时，自动清理旧预览图并在 `preview-state.json` 记明状态，旧图绝不会冒充最新版本。
- **“生成预览”不等于“模型已经看图”**：纯文本 CLI 环境下，看到 `[visual] Inspect updated preview image...` 后必须调用宿主看图能力打开图片检查。

## 三、创建画布与记录设计记忆

```sh
# 创建新画布（宽高各自 1..128，支持非方形如 32x24）
<PAD> create "work/pizza.json" --size 64x64 --palette "1=#C97A34;2=#F4C44E;3=#D6382E;4=#4D9832" --goal "64x64 透明底披萨切片"

# 更新精炼的设计记忆（跨会话/跨模型接续时立即可读；只记事实与意图，不写长段思考日志）
<PAD> design "work/pizza.json" --stage foundation --composition "左上主光，中心配料密集，尖端疏朗" --must-keep "罗勒叶压住番茄与肉片" "前沿多孔饼底厚度" --relations "leaf_1 压在 tomato 之上" --todo "补接触暗部"
```

查看当前画布全部状态（尺寸、修订号、阶段、设计记忆、调色板用量与语义对象树）：
```sh
<PAD> inspect "work/pizza.json"
```

## 四、统一绘制语法（`paint`）与原生语义对象

所有落笔统一通过 `paint` 原子执行——可通过 `--do` 传内联指令、`--file <路径>` 传 UTF-8 脚本文件，或 `--file -` 从标准输入传入。**任一行错误整批回滚，绝不污染画布**；成功整批算 1 次可撤操作并只刷新 1 次预览。

### 1. 简单画布（不使用语义标注）
```sh
<PAD> paint "work/icon.json" --do "row 5 3 1 2*4 3" "fill 84~85,88 3"
```

### 2. 带语义对象的批量绘制（中大画布推荐）
在批次里写 `obj <ID> ...` 即可自动创建/切换当前激活对象，后续所有涂出的不透明格子自动归属到该对象；擦成 `0`（透明）时自动清空归属，像素与语义绝不脱节：

```text
# 写入 work/blockin.txt，通过 <PAD> paint "work/pizza.json" --file "work/blockin.txt" 执行
colors "1=#C97A34;2=#F4C44E;3=#D6382E;4=#4D9832;5=#76C442"

obj toppings name="主配料群" kind=group role=focal
obj crust name="饼皮" role=support z=1
rect 4 4 4 20 1

obj cheese name="奶酪" role=support z=1
rect 8 6 16 14 2

obj tomato name="番茄片" parent=toppings role=hero z=2
rect 12 9 6 6 3

obj leaf_1 name="罗勒叶" parent=toppings role=hero z=3 notes="压住番茄与肉片交界"
rect 15 11 5 4 4

# 切回不归属状态继续画（可选）
obj none
```

### 3. 完整笔画指令与语义选区

| 指令 | 语法 | 说明 |
| --- | --- | --- |
| `colors` | `colors "5=#76C442;6=#1E2630"` | 追加连续色号或替换已有色号 |
| `obj` | `obj <id> [name=...] [parent=...] [kind=part\|group\|instance\|effect] [role=...] [z=N] [notes=...]` | 创建/更新并激活语义对象；`obj none` 取消激活 |
| `px` | `px X Y INDEX` | 单格落笔 |
| `row` / `col` | `row Y X INDEX...` / `col X Y INDEX...` | 连续行/列落笔，支持 `2*5`（连续 5 格色号 2） |
| `rect` | `rect X Y WIDTH HEIGHT INDEX` | 同色矩形 |
| `fill` | `fill <选区> INDEX` | 对选区填色（选区支持全局 ID 与语义选区） |
| `erase` | `erase <选区>` | 擦除选区为透明并自动清除归属 |
| `replace` | `replace <选区> FROM_IDX TO_IDX` | 仅把选区内色号 `FROM_IDX` 换成 `TO_IDX` |
| `assign` | `assign <选区> <obj_id\|none>` | 重新归属已有不透明像素（不改颜色，透明格不获归属） |
| `move` | `move <obj_id\|tree:group_id> DX DY` | 原子平移整个对象（含像素与归属，自动检查越界与锁态） |
| `layer` | `layer <id>` | 选中图层（不存在时在顶层新建）；旧 `px/row/col/rect/fill/erase` 默认作用于当前选中层 |
| `layer move` | `layer move <id> DX DY` | 平移整层的像素与归属（锁层或越界整批回滚） |
| `layer order` | `layer order <id> <index>` | 调整层序，`0` 为最底层 |
| `layer hide` / `layer show` | `layer hide\|show <id>` | 隐藏层不参与合成、预览与导出；对象仍保留 |
| `layer lock` / `layer unlock` | `layer lock\|unlock <id>` | 锁定后该层不可落笔、平移或调序 |

**支持的 `<选区>` 语法**：
- 全局格号：`136`、`1,3`、`119~121,136`
- 语义对象：`obj:leaf_1`（仅该对象直接像素）、`tree:toppings`（对象及其全部子对象）
- 其他快捷选区：`unassigned`（未归属的不透明像素）、`color:3`（当前为色号 3 的像素）、`all`（全部不透明像素）

先试跑不落盘加 `--dry-run`；只改局部不改原有对象归属时，直接不传 `--obj`（或在批次开头不切 `obj`），已有不透明格换色时会自动保持原归属！

### 4. 对象独立管理与锁定
```sh
<PAD> obj set "work/pizza.json" olive_1 --name "左上橄榄" --parent toppings --role support
<PAD> obj move "work/pizza.json" leaf_1 --dx -1 --dy 1
<PAD> obj lock "work/pizza.json" leaf_1         # 锁住已完成部件，防止误涂误移
<PAD> obj unlock "work/pizza.json" leaf_1
<PAD> obj rename "work/pizza.json" olive_1 olive_top
<PAD> obj delete "work/pizza.json" temp_mark --erase
<PAD> obj list "work/pizza.json"
```

## 五、检查视图、撤销、分叉与交付

```sh
# 低 Token 文本查询
<PAD> inspect "work/pizza.json"                              # 完整状态、设计记忆、色板与对象树
<PAD> inspect "work/pizza.json" --ids "335~339,367"          # 查格号坐标、色号、十六进制色与所属对象
<PAD> inspect "work/pizza.json" --obj leaf_1                 # 查单个对象的派生边界、像素数与色号
<PAD> inspect "work/pizza.json" --history                    # 查撤销栈
<PAD> inspect "work/03-refine.json" --diff "work/02-color.json"

# 按需视觉检查（绝不修改画布）
<PAD> view "work/pizza.json" "work/v-checker.png" --mode checker
<PAD> view "work/pizza.json" "work/v-bg.png" --mode bg-pair
<PAD> view "work/pizza.json" "work/v-gray.png" --mode gray --bg "#FFFFFF"
<PAD> view "work/pizza.json" "work/v-sil.png" --mode silhouette --bg "#FFFFFF"
<PAD> view "work/pizza.json" "work/v-grid.png" --mode grid
<PAD> view "work/pizza.json" "work/v-sem.png" --mode semantic                  # 语义归属图与图例
<PAD> view "work/pizza.json" "work/v-leaf.png" --mode numbered --obj leaf_1    # 按对象自动裁出邻域全局编号图
<PAD> view "work/pizza.json" "work/v-reg.png" --mode numbered --region 10 8 12 10
<PAD> view "work/grass.json" "work/v-tile.png" --mode tile3x3                  # 3×3 无缝平铺检查
<PAD> view "work/pizza.json" "work/v-cmp.png" --mode compare --diff            # 与上一步撤销状态对比（可加 --against）

# 原子撤销（像素、调色板、对象树、归属、设计记忆与锁态同步恢复）
<PAD> undo "work/pizza.json" 1

# 分叉出干净独立阶段节点（重置副本撤销栈，不改原稿，不覆盖同名文件）
<PAD> branch "work/01-base.json" "work/02-color.json" --lock-shape --stage color --export

# 正式导出成品 PNG（不含编号/网格/语义图）
<PAD> export "work/03-refine.json" --checker

# 面向人类的模块化阶段审稿板（仅并排真实存在节点，--ref 仅作原样粘贴展示）
<PAD> board "work/review.png" "work/01-base.json" "work/02-color.json" "work/03-refine.json" --labels "基础稿,上色稿,精修稿" --recommend 3 --title "三阶段审稿"
```

- 大画布（>32×32 即超过 1024 格）请求整图 `--mode numbered` 时会默认提醒改用 `--obj <id>` 或 `--region X Y W H`，如确需整张大图编号可显式追加 `--full`。
- 所有命令支持 `--json` 输出结构化结果。

## 六、MCP 工具速查（可选，可独立查阅）

> 本节是 MCP 速查，不需要为了接入或使用 MCP 通读上面的 CLI 长文；绘画流程与审美指南见 `SKILL.md` 与各阶段文档。

若宿主支持 MCP 工具结果返回原生 `ImageContent`，可直接启动本 Skill 目录下的 stdio 脚本（仅标准库 + Pillow，共享 `pixelpad_core.py`、`pixelpad_render.py`、`pixelpad_ops.py`；可选实时工作台只用本机 Node.js 内置模块，仅监听 `127.0.0.1` 临时端口）：

```text
python -X utf8 "<skill-dir>/scripts/pixelpad_mcp.py"
```

- **共享 HTML 实时工作台**：当前 MCP 服务周期首次成功创建画板（含创建新画布的分支）时自动用系统浏览器打开公用只读工作台一次，后续新建画板只追加卡片；同根多进程共享、按真实提交经 SSE 更新、最后一个进程退出即释放。`PIXELPAD_WORKBENCH=0` 完全关闭；`PIXELPAD_WORKBENCH_OPEN=0` 仅关闭自动打开浏览器；对既有 MCP 工具清单与回复无影响。

- **工作根**：所有文件参数（`canvas`、`destination`、`against`）解析后必须位于工作根内；工作根由环境变量 `PIXELPAD_MCP_ROOT` 指定，未设置时为进程当前目录。相对路径按工作根解析；越出工作根的路径直接拒绝。
- **核心环境变量**：`PIXELPAD_ARCHIVE_DIR`（若设置，核心在每次提交时写入不可变归档记录与预览）由 `pixelpad_core` 处理；MCP 不解析该目录，也不额外暴露其内容。
- 不启用 MCP 时，独立 CLI 工作流同样完整可用。

| 工具 | 用途与返回 |
| --- | --- |
| `pixelpad_open` | `action=open\|create\|branch`；返回紧凑状态、自底向上图层摘要与至多一张预览（`preview_mode=checker\|clean\|none`） |
| `pixelpad_paint` | 一次原子提交一批编辑（结构化 `ops` 或旧字符串 `strokes` 二选一）；返回修订/差异/图层摘要，默认至多一张 PNG；可传 `expected_rev` 拒绝陈旧提交 |
| `pixelpad_meta` | 更新 `design` 记忆或对象（`obj_op`） |
| `pixelpad_inspect` | 低 Token 文本/JSON 查询：`status`、`ids`、`obj`、`layers`（自底向上图层摘要）、`history`、`diff` |
| `pixelpad_view` | 按需渲染检查视图（checker/clean/native/gray/silhouette/numbered/grid/bg-pair/tile3x3/semantic/compare），支持 `obj` 自动裁剪与 `region` 局部检查 |
| `pixelpad_undo` | 原子撤销 N 步（像素、图层、调色板、对象、设计记忆与锁态），返回单张 PNG（可 `preview_mode="none"` 关闭） |
| `pixelpad_export` | 写出原尺寸 1× PNG 与整数倍放大 PNG（可选 checker/numbered），不混入编号/网格/语义色 |

### 结构化 JSON 批次（`pixelpad_paint` 的 `ops`）

- 同一批可新建/选择图层、跨层修改、移动/调序/隐藏/锁定图层，并在核心一次提交、一次保存、只产生一个撤销节点；任一操作无效或核心拒绝（越界、锁层、锁对象等）**整批回滚**，不污染画布。
- 用分组 `{"layer":"bg","ops":[...]}` 或 op 字段 `"layer":"bg"` 指定目标层，减少重复层 id；未指定时沿用本批当前选中层。`{"op":"layer","id":"bg"}` 选中该层，不存在时在顶层新建。
- `expected_rev`（整数）：等于画布当前修订才提交，否则报错且不写盘。
- 预览：默认**至多一张**原生 MCP `ImageContent`（`preview_mode="checker"` 默认，`"clean"` 为干净透明稿）；`preview_mode="none"` 完全关闭图片；`preview_region=[x,y,w,h]`（1 起坐标）只返回局部裁剪。`include_compare` / `include_focus` 仅在显式开启时追加额外图片；不逐笔推图、不常规返回全量 JSON。
- 旧字符串 `strokes` 仍兼容（与 `ops` 互斥，不能同时提交）；顶层 `obj` 仍可指定默认语义对象。

| op | 字段（均严格校验，未知字段拒绝） | 作用 |
| --- | --- | --- |
| `layer` | `id` | 选中/新建图层 |
| `layer_move` | `id` 或 `layer`（省略用当前选中层）、`dx`、`dy` | 平移整层（非零位移） |
| `layer_order` | `id` 或 `layer`、`index`（0 为底层） | 调整层序 |
| `layer_hide` / `layer_show` | `id` 或 `layer` | 隐藏/显示图层 |
| `layer_lock` / `layer_unlock` | `id` 或 `layer` | 锁定/解锁图层 |
| `colors` | `values`: `{"1":"#RRGGBB", ...}` | 修改或按连续色号追加调色板（1..255；0 固定透明） |
| `obj` | `id`、`name?`、`parent?`、`kind?`、`role?`、`z?`、`notes?` | 创建/更新并激活语义对象 |
| `obj_none` | — | 取消激活语义对象 |
| `px` | `x`、`y`、`index` | 单格落笔 |
| `row` / `col` | `x`、`y`、`indices` 或 `runs:[{"index":i,"count":n}]`（二选一） | 行向右 / 列向下连续落笔 |
| `rect` | `x`、`y`、`w`、`h`、`index` | 同色矩形 |
| `fill` / `erase` | `selector`（`fill` 另需 `index`） | 选区填色 / 擦除（并清归属） |
| `replace` | `selector`、`from`、`to` | 选区色号替换 |
| `assign` | `selector`、`id`（或 `"none"`） | 重新归属不透明像素 |
| `move` | `id`、`tree?`（bool）、`dx`、`dy` | 平移对象（`tree=true` 含子树） |

- 坐标从 1 开始；`index` 为 0（透明）或当前/本批扩展后调色板内的有效色号；不连续调色板、越界、类型错误、互斥字段同时出现都会被拒绝。
- `selector` 必须恰好包含一种键：`{"cells":[全局格号...]}`、`{"rect":[x,y,w,h]}`、`{"obj":"对象id"}`、`{"tree":"对象id"}`、`{"color":色号}`、`{"all":true}`、`{"unassigned":true}`。
- 图层 id 为 1..32 位 `[A-Za-z0-9_-]`（首字符为字母或数字），且不能使用 `move/hide/show/lock/unlock/order` 等动作词。

最小接口示例（同批建两层、修改后移动前景层；一次提交一个历史节点）：

```json
{"canvas":"work/a.json","expected_rev":0,"ops":[
  {"op":"colors","values":{"1":"#E03030","2":"#30B050"}},
  {"layer":"bg","ops":[{"op":"rect","x":1,"y":1,"w":8,"h":8,"index":1}]},
  {"layer":"fg","ops":[{"op":"rect","x":3,"y":3,"w":3,"h":3,"index":2},{"op":"layer_move","dx":1,"dy":0}]}
]}
```
