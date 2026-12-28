# GPT-6.3 Astra

[返回作品展示](../README.md) · [猫咪对照](#cat-16) · [水果自由创作](#fruits-16) · [扳手与电炉 16×16](#wrench-furnace-16) · [精灵弓箭手 64×64](#archer-64) · [精灵弓箭手 48×48](#archer-48) · [跨题材对照](cross-subject/README.md)

<a id="cat-16"></a>

## 猫咪：同一张参考图，三种画法

三幅作品的画布都是 16×16。前两幅保留了猫的胸口和前爪，自由发挥稿选择脸部特写，把更多像素留给了耳朵、眼睛和嘴套。

![猫咪参考图与三幅像素画：无 Skill、有 Skill 带约束、有 Skill 自由发挥](cat-16/compare-4col.png)

| [参考原图](cat-16/reference.png) | [无 Skill](cat-16/no-skill.png) | [有 Skill（带约束）](cat-16/with-skill.png) | [有 Skill（自由发挥）](cat-16/with-skill-free-1.png) |
| :---: | :---: | :---: | :---: |
| <img src="cat-16/reference.png" width="48" alt="AI 生成的猫咪参考图"> | ![无 Skill 原尺寸](cat-16/no-skill.png) | ![带约束原尺寸](cat-16/with-skill.png) | ![自由发挥原尺寸](cat-16/with-skill-free-1.png) |

<details>
<summary>展开带约束稿的五个阶段，查看三次精修的差异</summary>

| 基础 | 上色 | 精修一 | 精修二 | 定稿 |
| :---: | :---: | :---: | :---: | :---: |
| ![猫咪基础造型](cat-16/stages/01.png) | ![猫咪上色](cat-16/stages/02.png) | ![猫咪第一次精修](cat-16/stages/03.png) | ![猫咪第二次精修](cat-16/stages/04.png) | ![猫咪第三次精修后的定稿](cat-16/stages/05.png) |

[并排查看无 Skill 与带约束稿](cat-16/compare.png)

</details>

<a id="fruits-16"></a>

## 水果：一句话让模型自由发挥

每次都从同一套 `draw-pixel-art` 开始，给出一张参考照片、题材和 16×16 的尺寸。以苹果为例，当时的提示词是：

> 加载 `skills/draw-pixel-art/SKILL.md`，参考 `work/trial/reference.jpg` 画一个 16×16 的苹果，自由发挥。

复现时，把 `work/trial/reference.jpg` 换成你自己的照片路径。三种水果都只有自由发挥稿，因此单独展示，不和其他模型的作品拼成对照。

![GPT-6.3 Astra 自由绘制的苹果、菠萝和香蕉，均为 16×16](fruits-16/free-fruits-strip.png)

| 原尺寸透明 PNG | [苹果](fruits-16/free-apple.png) | [菠萝](fruits-16/free-pineapple.png) | [香蕉](fruits-16/free-banana.png) |
| --- | :---: | :---: | :---: |
| 16×16 | ![苹果原尺寸](fruits-16/free-apple.png) | ![菠萝原尺寸](fruits-16/free-pineapple.png) | ![香蕉原尺寸](fruits-16/free-banana.png) |

### 苹果

先看果柄两侧的凹口，再看亮面和暗面怎样把果身分成几个大色块。前两张是同一轮里保留下来的两版造型。

| 基础稿 | 调整轮廓 | 上色 | 精修定稿 |
| :---: | :---: | :---: | :---: |
| ![苹果基础稿](fruits-16/stages/apple/01.png) | ![苹果调整后的基础稿](fruits-16/stages/apple/02.png) | ![苹果上色](fruits-16/stages/apple/03.png) | ![苹果精修定稿](fruits-16/stages/apple/04.png) |

### 菠萝

基础稿先分出叶冠和果身，上色后再用错开的亮点和暗点表现果眼。

| 基础稿 | 上色 | 精修定稿 |
| :---: | :---: | :---: |
| ![菠萝基础稿](fruits-16/stages/pineapple/01.png) | ![菠萝上色](fruits-16/stages/pineapple/02.png) | ![菠萝精修定稿](fruits-16/stages/pineapple/03.png) |

### 香蕉

先看弧线能不能读成香蕉，再看下缘的暗面怎样表现厚度。最后一轮提亮了右上方的果柄切口。

| 基础稿 | 上色 | 精修定稿 |
| :---: | :---: | :---: |
| ![香蕉基础稿](fruits-16/stages/banana/01.png) | ![香蕉上色](fruits-16/stages/banana/02.png) | ![香蕉精修定稿](fruits-16/stages/banana/03.png) |

<a id="wrench-furnace-16"></a>

## 扳手与电炉：从图标到方块

左：无 Skill，右：有 Skill（按任务要求分组）。两题都是独立会话，使用 GPT-6.3 Astra（推理强度 `high`）和 PixelPad MCP，没有提供参考图。每题只给了一次初始提示，没有追加人工修改意见；电炉有 Skill 组没有独立确认加载记录。

<a href="wrench-furnace-16/README.md"><img src="wrench-furnace-16/overview.png" width="460" alt="扳手与电炉总览：左列为无 Skill，右列为有 Skill"></a>

[查看原尺寸贴图、电炉四向图、两套电炉六面原图和完整绘制过程](wrench-furnace-16/README.md)。这两题独立展示，不计入 16 组跨题材对照。

<a id="archer-64"></a>

## 精灵弓箭手：使用同一套工具，加载 Skill 有什么不同？

两次独立绘制都使用 GPT-6.3 Astra、同一张 64×64 单视角参考图、相同的 `xhigh` 推理强度和 PixelPad MCP。一边加载 `draw-pixel-art`，另一边不加载绘画 Skill；除这一点和保存路径外，两次绘画要求相同。每种条件只画了一次，作品按交稿时的状态展示，不作排名。

![精灵弓箭手单视角参考图、无 Skill 与有 Skill 两幅 64×64 半身像，同倍率展示](archer-64/compare.png)

[单视角参考图](archer-64/reference.png) · 原尺寸：[无 Skill](archer-64/b.png) / [有 Skill](archer-64/a.png)

<details>
<summary>绘制过程与提示词</summary>

**无 Skill**

> 不加载绘画 Skill，用 PixelPad MCP 参考 work/reference.png，自由发挥画一张 64×64 透明底的精灵弓箭手角色卡半身像素像，在 p1/ 保存可编辑分层画布并导出原尺寸和放大预览。

**有 Skill**

> 加载 draw-pixel-art，用 PixelPad MCP 参考 work/reference.png，自由发挥画一张 64×64 透明底的精灵弓箭手角色卡半身像素像，在 p2/ 保存可编辑分层画布并导出原尺寸和放大预览。

`p1/` 和 `p2/` 是两次绘制各自的保存目录。上方并排图从左到右依次是参考图、无 Skill、有 Skill；原尺寸链接与两套过程图也先列无 Skill，再列有 Skill。下方过程图按保存顺序逐帧展示全部真实画布修订，画面相同的修订也保留。

<details>
<summary>无 Skill · 完整过程（19 次修订）</summary>

![精灵弓箭手 无 Skill 完整过程：修订 1 至 19](archer-64/stages-b.png)

</details>

<details>
<summary>有 Skill · 完整过程（15 次修订）</summary>

![精灵弓箭手 有 Skill 完整过程：修订 1 至 15](archer-64/stages-a.png)

</details>

</details>

<a id="archer-48"></a>

## 精灵弓箭手：48×48 里，给弓留多少空间？

三幅画参考同一张 AI 生成的三视图。C 和 A 都只说「半身像」：C 把弓放在左下角，金色胸针和披肩占了画面下方的大半；A 让弓沿左侧向上延伸，还画出了握弓的手。B 明确要求胸像裁切，省去了弓，双耳几乎横跨整张画布。

![精灵弓箭手：AI 三视图、仅用填色工具的 C、加载 Skill 自由取景的 A 和明确取景的 B](archer-48/compare-cab.png)

[AI 三视图](archer-48/reference.png) · 48×48 透明原图：[C](archer-48/c.png) / [A](archer-48/a.png) / [B](archer-48/b.png) · [单看 A 和 B 的取景差异](archer-48/compare.png)

想看取景提示的影响，可以先比较 A 和 B，两者都使用 `draw-pixel-art`。C 没加载绘画 Skill，只用独立填色工具。C 和 A 连工具也不同，不能把成品差异全归因于 Skill。

<details>
<summary>查看三条绘画提示词</summary>

**C · 仅用填色工具**

> 只用填色工具 fill.py，不加载任何绘画 Skill，参考 work/reference.png，为这个精灵弓箭手画一张 48×48 透明底的角色展示卡片半身像。保留可编辑画布并导出原尺寸和放大预览。

**A · 极简提示**

> 加载 draw-pixel-art，参考 work/reference.png，为这个精灵弓箭手画一张 48×48 透明底的角色展示卡片半身像素像。保留可编辑画布并导出原尺寸和放大预览。

**B · 明确取景**

> 加载 draw-pixel-art，参考 work/reference.png，为这个精灵弓箭手画一张 48×48 透明底的角色展示卡片半身像素像。
>
> 这里的“半身像”指游戏角色卡片常见的胸像/上身裁切：只画单个正面或微侧视角的角色，画面从头顶发饰与高马尾一直裁到胸口至上腰部左右，不把腿脚或三视图并排塞进画布；把有限像素优先留给神态眉眼、精灵尖耳、白发马尾轮廓以及领口披肩与胸针等角色标志特征。保留可编辑画布并导出原尺寸和放大预览。

`work/reference.png` 指这张三视图。C 使用的 `fill.py` 是这次对照用的独立工具，不是 Skill 的一部分。

</details>

<details>
<summary>C 的绘制过程 · 262 步中选取 7 步</summary>

C 在同一张画布上先铺银发和马尾，再画脸和披肩，到第 159 步才画完弓。后面又调整了眼神、弓和衣饰，最后补上几缕飘发。填色工具在像素发生变化时保存一次画布，和 A、B 的节点记录方式不同，不能直接用步数比较工作量。

![仅填色工具版：第 13、73、117、143、159、248、262 步的画布](archer-48/stages-c.png)

</details>

<details>
<summary>A 的绘制过程 · 10 个节点</summary>

前两张是不同构图的试稿。正式画布采用第一张的构图，把弓放在画面左侧，马尾放在右侧。

![极简提示版：两次构图试稿、铺色、塑造轮廓、上色和精修](archer-48/stages-a.png)

</details>

<details>
<summary>B 的绘制过程 · 11 个节点</summary>

先调整发束与披肩的比例，分开耳坠和卷发，再逐步画出眼神、银发的明暗和胸针的金边。

![明确取景版：从基础造型到眉眼、发饰和胸针的逐步修改](archer-48/stages-b.png)

</details>

[查看参考图来源](../README.md#参考图来源) · [返回项目主页](../../../README.md)
