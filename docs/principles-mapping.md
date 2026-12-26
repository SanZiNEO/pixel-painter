# 绘画原理映射与架构核对记录（维护文档）

本文件仅供项目维护者核对 `skills/draw-pixel-art/` 对绘画原理与实测经验的完整覆盖，**不是**运行时依赖。所有运行时文档均以画师直导代理的语言写成，不引用外部书目、笔记编号、特定模型或历史实现。

## 一、核心原理与实测经验 → 文档落点映射

| 原理 / 经验来源 | 核心判断依据与边界 | 运行时文档落点 | 验证场景 |
| --- | --- | --- | --- |
| 本体论与基础明暗 | 简化 + 每像素有意义；四条明暗律（反光不得亮过亮部）；色相偏移；少画 1 格错开破条带；AA 仅放拐角 | `01-foundation.md`、`02-color.md`、`topic-form-and-exaggeration.md`、`topic-diagnosis.md` | 苹果、橙子、铁剑 |
| 固定画布规范与视角 | 固定画布反推“必读特征 → 像素预算”；风格信息密度；100% 视图 vs 放大视图；等长直线片段表；等轴测 2:1 不混消失点 | `00-composition.md`、`01-foundation.md`、`topic-form-and-exaggeration.md`、`topic-scale-and-structure.md` | 16/32/64 尺寸对照、非方形画布 |
| 实作排错与曲线经济 | 曲线重“省”减少多余转折；宽→窄分部调色与颜色互相制约；扁平的本质是明度差太小；阶段分叉存档 | `01-foundation.md`、`02-color.md`、`topic-diagnosis.md` | 线装书、橙子、面包 |
| 可读性、剪影与符号 | 可读性第一；先粗后凿；无轮廓也有线；五型轮廓与 sel-out；45° AA 凹凸权重；灰色百变与色带复用；手眼符号化；间距与切线；盲看验收 | `01-foundation.md`、`02-color.md`、`04-outline.md`、`topic-form-and-exaggeration.md`、`topic-diagnosis.md` | 猫、人物小头像、杯柄、剑刃 |
| 形体概括与夸张 | 拆形 → 减法 → 夸张三动作；放大区分性特征而非细节数；防范色义误读；写实任务不自动 Q 版化 | `00-composition.md`、`01-foundation.md`、`topic-form-and-exaggeration.md` | 苹果、香蕉、猫 |
| 材质与重复结构 | 渐变管过渡/纹理管手感；4 色起手；干净形状 > 随机噪点；100% 不透明；区分重复实体 vs 表面纹理 vs 无缝地块 | `01-foundation.md`、`02-color.md`、`topic-materials.md` | 葡萄、菠萝、面包、玻璃、金属、草地 3×3 |
| 审美诊断与轮内循环 | 六大维度作诊断目录；九种检查法；绘制→看图→诊断→单假设修改→对比→留/撤贯穿全轮；不默认最后一版最好 | `SKILL.md`、`03-refine.md`、`topic-diagnosis.md` | 全测试集 |
| 实测案例：三尺寸披萨 | 防止跳过中层结构（配料叠压、接触影、奶酪起伏、饼底厚度）直接点微细节（番茄籽）；抑制等权黑环抢焦 | `00-composition.md`、`01-foundation.md`、`03-refine.md`、`topic-scale-and-structure.md` | T8 披萨 16/32/64 |
| 实测案例：葡萄 vs 菠萝 | 区分重复实体（第一轮即分单元与轮廓起伏）与表面纹理（先立大体积再局部暗示）；不写死固定颗数 | `01-foundation.md`、`topic-materials.md` | T3 葡萄、T4 菠萝 |
| 实测案例：香蕉 | 单根 / 一把 / 精确计数 / 忠实还原四类任务按需取舍，共柄与端头错位，不机械塞入六根 | `00-composition.md`、`01-foundation.md`、`02-color.md` | T5 香蕉 |
| 实测案例：猫 | 主动构图不等于必须转侧；正面神态与补形负形（尾巴不贴脚成底座）；修改方向错可回退 | `00-composition.md`、`01-foundation.md`、`topic-diagnosis.md` | T7 猫 |
| 实测案例：线装书 | 功能连接优先（线穿孔绕脊）；禁止未要求装饰抢焦；地影在锁形前决策 | `00-composition.md`、`01-foundation.md` | T6 线装书 |
| 实测案例：草地 3×3 | 无缝不等于自然；用 `--mode tile3x3` 检查高反差锚点波点、同向钩形与周期条纹 | `03-refine.md`、`topic-materials.md`、`pixelpad.md` | T9 草地 3×3 |
| 实测案例：纯透明棋盘格 | 透明棋盘格严格仅作用于色号 `0`，不透明主体像素 RGB 100% 不变（由自动化像素测试保证） | `pixelpad_render.py`、`pixelpad.md` | `tests/test_pixelpad.py` |
| 原生语义画布（`pixelpad/2`） | 权威数据与工作历史/预览分离；派生属性实时计算；像素与语义强一致；支持无语义简单画布与跨会话恢复 | `pixelpad_core.py`、`pixelpad_render.py`、`pixelpad.py`、`pixelpad_mcp.py` | `tests/test_pixelpad.py` |
