# GPT-6.3 Astra

[返回作品展示](../README.md) · [猫咪对照](#cat-16) · [水果自由创作](#fruits-16)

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

[查看参考图来源](../README.md#参考图来源) · [返回项目主页](../../../README.md)
