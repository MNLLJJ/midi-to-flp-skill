---
name: midi-to-flp-skill
description: Build or patch FL Studio .flp projects directly from MIDI or script - section-sliced patterns (MIDI markers or auto), FLEX generators with GM presets, per-program channel splitting, pitch bend as FL slide notes, automation clips linked to the correct channel and parameter (event 227), plus a note-reconciliation report. Includes an offline validator, a link decoder, and a cross-version compatibility matrix (FL 20.8 / 21+ / 2026). Use when generating, patching or validating FLP files, or when playlist items, FLEX presets, slide notes, automation clips or automation links behave unexpectedly.
version: 0.3.0
agent_created: true
---

# MIDI → FL Studio 工程（FLP）

把 MIDI 直接编译成 `.flp`，不走 FL 的手工操作。凡是"FL 内部格式没人写清楚"的地方，
用**让 FL 自己写一遍再提取**或**扫真实工程统计取证**来解决，而不是靠猜。

## GUI：默认自动化，例外才打招呼

这个技能的前提就是**用户已经装了 FL**，所以需要点界面时**直接做**——能脚本化的脚本化，
必须点界面的就合成点击/按键，不要动辄回头问用户。

只有下面几种情况先停一下（用提问工具，一次说清「要做什么 + 占用多久」）：

1. **用户正在用 FL**：FL 单实例，抢焦点会打断他手上的活（先 `tasklist | grep -i fl64` 看）；
2. **要覆盖用户未保存的工程**（例如导入 MIDI 时会问「开始新项目」）；
3. 需要改系统级设置 / 装东西 / 重启应用。

操作完把前台窗口还给用户原来在用的窗口。

## 何时使用

- 要把 MIDI 批量转成 FL 工程，且要求分段切片、段落标记、自动化片段对齐；
- 要改已有 FLP 的播放列表/音符/通道/自动化链接（脚本改，不用 GUI）；
- FL 里出现"片段无限长"、"FLEX 没声音"、"滑音没效果"、"自动化连到别的通道"、
  "自动化只有首尾两点"、"自动化片段几百小节"这类症状；
- 需要判断某个字段到底是文件问题还是 FL 读取器问题。

## 核心心法（先读这五条，能省几小时）

1. **FL 的读取器比文档可信度低，比"猜"可信度高。** 拿不准就做**单变量实验**：造最小工程 → FL 打开 → 看现象 → 改一处 → 再看。
2. **让 FL 自己写一遍，再提取。** FLEX 音色拿不到？用 FL「导入 MIDI → 通道类型 FLEX」生成通道，再把 `213` 插件块搬进自己的文件。字段不知道填什么？让 FL 存一个含该结构的工程，读它的字节。
3. **第三方库的字段定义可能是错的。** PyFLP / JsFLP 对 `227` 的 `parameter_data` / `destination_data` 只对 FL 20.x 成立，FL 2026 把参数和模块写进 `_u4`。要真值就**扫真实工程统计**（见 `references/flp-pitfalls.md` §E3）。
4. **验证要对准"谁在解释这份文件"。** FL 对 `227` 只照抄不校验，所以"保存后回读一致"**不能**证明链接生效——必须在界面里看「目标链接」（FL 2021+；20.8 无此面板，见 §6 的退路）。
5. **宁可不连，不要连错。** 错误的自动化链接会乱改别的通道，听感破坏比"没连"严重。
6. **模板块要在"下一段结构"处截断。** 通道块只按下一个通道收尾，最后一个通道会吞掉模板的 Pattern 与时间标记——产出里凭空多出 `Default / Colored / MIDI / Timemarkers` 和十几条 `3/2` 标记。`template._block()` 现在遇 `143/65/99/236/148` 都截断。

## 跨版本兼容矩阵

同一份文件要能同时被目标版本打开，下面几条是**硬约束**（都踩过）：

| 项 | FL 20.8 | FL 21+ / 2026 | 结论 |
|---|---|---|---|
| 自动化通道块的 `41/48/104/50/170/51` | **报「包含无效数据」直接退出** | 可有可无 | **不要写**（`AUTO_FIELDS=1` 才会写） |
| `234` 载荷第 8 字节 | 0 | 0 | 写 **0**（写 1 会退化成只画首尾两点） |
| `234` 点坐标单位 | beat | beat | 写入前 `pos / PPQ` |
| 播放列表轨道数 | 1000 | 500 | 写 500，两边都能读 |
| 文件布局 | 平铺 | 平铺 / 255 容器 | 写平铺，双方都认 |
| 单实例锁 | 20.8 与 21+ **不能同时开** | 同左 | 动 GUI 前先确认 `tasklist` |
| 文件头的 PPQ | 只认 FL 自己的取值（48/72/96） | 同左 | **写 96**；写 480 会被当成 384 读，全曲变 4/5 速（音符 5/4 长），BPM 却不变 |

## 第 0 步：环境自检

```bash
python scripts/check_env.py          # 加 --json 便于 CI
```

- 依赖只有 **mido >= 1.2.10** 与 **Python 3.10+**；3.10.11 / 3.13.14 / 3.14.10 / 3.15.2 实测通过。
- 自检会现场生成 8 音符 MIDI，走完整的「解析 → 构建 → 校验」；末行 `READY` 才继续。
- **不要安装 PyFLP**：核心路径没有 `import pyflp`；2.2.1 在 3.13+ 报
  `TypeError: EventEnum has no members`，且 `VALID_PPQS` 不接受 480。
- 常见失败：`mido MISSING` → `pip install mido`；`no skeleton` → 确认 FL 安装或
  `scripts/ref/FL 20.8.4.flp` 存在；`smoke FAILED` → 看它打印的 report 行定位丢音。

## 开工前：新 MIDI 适配检查表

| 检查 | 现在的行为 | 你要做的 |
|---|---|---|
| 速度 | 扫**全部轨**建 tempo map；多处变速会自动生成 tempo 自动化片段 | 打印 `song.bpm` 核对首个速度；速度超出 `[10,522]` 要调 `TEMPO_RANGE` |
| 空轨 | 无音符的轨被丢弃 | 确认通道数 = 轨数 × 音色数（program） |
| 音色切换 | 一轨内 program change 会拆成多个通道，命名 `04A` / `04B` | 看打印的 `flex` 映射表，确认两段都拿到音色 |
| MIDI ch10 | 强制命名 `NN Drum Kit` | 确认它真是鼓；放错通道的旋律要改回音高乐器 |
| PPQ | `TARGET_PPQ` 不在 `48/72/96` 时**自动降到 96** 并告警（`PPQ_FORCE=1` 才保留） | 480/960 PPQ 的 MIDI 必须靠这条降采样，否则速度错 4/5 |
| 段落 | 有 MIDI marker 就用 marker 当段落；没有才 `auto_sections()` | **必读打印结果**；不对就传 `sections=[(名, 起, 止), ...]`（0 基小节） |
| 拍号 | MIDI `time_signature` 变化写成时间标记（`148/33/34/205`） | 变拍号段落要抽查标记是否落在正确小节 |
| 元数据 | `title / genre / artist / url` 都是参数 | 需要就传，别让骨架工程的作者/链接漏进交付 |

`auto_sections()` 只是提案：按相邻小节"响着的轨道集合差异"打分取峰。实测一首 52 小节曲子，
自动给出 0/1/11/19/27/33/42/51，手工判定是 0/2/10/19/27/33/43/50——**够当起点，不够当交付**。

## 工作流

### 1. 建骨架（自动发现）
`scripts/flp/template.py` 从工程里抽**结构原型**：prologue / 生成器通道块 / 自动化通道块 /
轨道记录 / 混音器。查找顺序：

1. `FLP_REF` 环境变量（或 `build(ref=...)`）；
2. 仓库自带的 `scripts/ref/*.flp`（可选，没有就跳过）；
3. **FL 安装目录**里的模板：`Data/Templates/**/*.flp` 中第一个"有生成器通道 + 有自动化通道"的，
   按通道数从少到多挑（`Advanced/Electronic/Drum & Bass.flp` 通常胜出）。

混音器永远单独取自 `Data/Templates/Empty/Empty.flp`（可用 `MIXER_REF` 覆盖）。
原型按**结构**识别，不认 iid：生成器通道 = 带 `213` 的块，自动化通道 = 带 `234` 的块。
载入时会把骨架自带的 `227` 链接和 `217` 循环选择剥掉，否则会混进一批指向不存在通道的假链接。

> FL 21+ 保存的文件是 **255 容器格式**（`255` + varint 事件 id + varint 长度 + 数据），
> `scripts/flp/rawflp.py` 的 `parse_events()` 会自动展开；**PyFLP 不行**（会解析跑飞）。
> 当模板仍建议用 FL 20.8 存出的工程：平铺格式最省事，也方便逐字节对照。

### 2. 解析 MIDI → 中间模型
`scripts/flp/midi_model.py`：音符、CC、弯音、段落、marker、拍号。要点：

- `MidiTrack.channel` 从**任意通道消息**回填（不能只看 `program_change`，鼓轨没有 program）；
- `program_at(tick)` 在首个 program change 之前返回 **0**（不是"第一个 program"，否则前奏会串音色）；
- `song.markers` / `song.time_sigs` 收全部轨并去重，`song.sig_at(tick)` 取该点生效拍号。

**弯音换算是坑**：`fine = 120 + bend/8192*20`（±20 单位 = ±200 音分）。写成 `*240` 会得到 ±1 个八度
（现行策略更保守：主音符一律 120，弯音只走滑音音符的半音台阶，不烘微调）。

### 3. 切片 + 写播放列表
`scripts/flp/build_flp.py`。片段项 32 字节，**长度必须同时写在 `+8` 和 `+28`（都是整数 tick）**，
否则 FL 会把 `+28` 的浮点比特当长度，出现"几百万小节"。
自动化片段例外：它的 `+28` 本来就是 `float(length/ppq)`，校验器按这个判据放过。

**一轨多音色**：按 `program_at(note.start)` 把每条轨拆成若干 `(program, notes)`，
每条一个 FL 通道，命名 `04A String Ensemble` / `04B Slow Strings`；CC/弯音按原 MIDI 通道
复制到每个分段（同一通道的控制量对每段都成立）。

调用签名：
```python
build(midi, out, ref=None, sections=None, title=None, artist=None,
      flex_ref=None, shift_to_zero=None, genre="MIDI Import", url="",
      flex_map=None, report_path=None)
```
- `sections`：`[(名, 起, 止), ...]`，0 基小节；给了就**以它为准**（不平移、不微调）。
- 不给 `sections`：**有 MIDI marker 就用 marker 当段落**（按 tick 切，名称沿用 marker），
  没有 marker 才 `auto_sections()`。`sections="auto"` 可强制自动提案。
- `shift_to_zero=True` 把首音符对齐到第 1 小节（自动分段时默认开；marker/显式分段不位移）。
- `ref`（骨架）和 `flex_ref`（FLEX 状态块）是两件事，混用会得到"没音色"的空工程。
- `report_path`：对账报告路径，默认 `<out>.report.json`；`REPORT=0` 关闭。

> 自动化行**不是**排在所有通道之后，而是紧随其所属通道的行（`param_rows` 就地递增）。

### 3.1 构建报告（每次必看）

构建结束打印一行，并写 `<out>.report.json`：

```
report: notes 241/241 (+8 slides), dropped 0, cc mapped {10: 2, 7: 35} / ignored {64: 2, 11: 33},
        sections markers(4), sigs 1
```

| 字段 | 含义 |
|---|---|
| `notes / expected_notes` | 实际写入 / 落在段落内的源音符数；不等就报错 |
| `dropped_notes` | 段落之外的源音符（`source_notes - expected_notes`） |
| `slides` | 由弯音生成的滑音数（额外，不占对账） |
| `cc_mapped / cc_unmapped` | 已映射的 CC（7/10）与**被忽略**的 CC（11/64/…） |
| `channels_detail` | 每通道 `source_notes` / `written_notes`，用于定位丢音发生在哪条轨 |
| `sections_source` | `markers` / `auto` / `explicit` |

`STRICT_NOTES=1`（默认）时，`written != expected` 直接抛异常；排查阶段可设 `STRICT_NOTES=0`
只告警。**交付前必须看到 `dropped 0`**，否则先查段落切点。

### 4. FLEX 音色
先确认 FL 没在跑（`tasklist | grep -i fl64`）；跑着就先问一句或等它闲下来。

1. FL：文件 → 导入 → MIDI 文件 →（系统对话框选 MIDI）→ FL 的「导入 MIDI 数据」对话框 → 接受 → 另存为 `ref_with_flex.flp`；
2. 解析该 FLP，取每个通道的 `213`（2707 字节状态块）与 `201`（UTF-16 的 `"FLEX"`）；
3. `build(..., flex_ref='ref_with_flex.flp')` 重跑（或设 `FLEX_REF`）。

> **两级对话框**：先 Windows「打开」，再 FL「导入 MIDI 数据」。后者「通道类型」默认已是 FLEX，
> 真正要小心的是「开始新项目」会**替换当前工程**。
>
> **参考工程必须用同一份 MIDI 生成**：构建只断言数量（`len(flex_blocks) == len(channels)`），
> 顺序错了不会报错，只会把钢琴音色装到鼓轨上。
>
> **按 `213` 里的预设名挑块，别按通道名挑**：事件 `203` 的通道名只是 GM 标签
> （program 0 → "Acoustic Grand"），真音色在 `213` 状态块的 ASCII 字符串里
> （`General Midi Library | Acoustic Piano` / `Drum Standard Kit`）。曾把标着
> "Acoustic Grand" 但实际是 `Drum Standard Kit` 的块复制到 5 轨，FL 里全变成鼓组。
> 详见 `references/flp-pitfalls.md` §E10。
>
> 只改 `213` 里的包名/预设名**不会**改变声音，参数才是声音。

**选块的两种方式**（默认按顺序，风险最高）：

- 默认：参考工程的第 i 个通道 → 歌曲第 i 个通道，数量必须相等，否则直接报错；
- `flex_map={0: "Acoustic Piano", 3: "Marimba"}`（或环境变量 `FLEX_MAP="0=Acoustic Piano,3=Marimba"`）：
  按 **`213` 里的预设名**挑块，参考工程通道数不必相等。**参考工程不是同一份 MIDI 生成时，必须用它**。

构建会打印一张 `flex NN <通道名> -> <预设名>` 对照表，并对"旋律轨拿到 *Kit* 预设 / 鼓轨拿到旋律预设"
告警——通道名只是 GM 标签，预设名才是真相（见 `references/flp-pitfalls.md` §E10）。

### 5. 弯音 → 滑音音符
按**半音台阶**聚合弯音曲线，每段一个滑音音符：`flags |= 0x4008`、`key = 主音符 + 半音数`、
长度 ≥ 1/16 音符、上限半拍。逐事件切（1–3 tick）等于没效果。滑音只对 FL 原生乐器有效。

### 6. 自动化链接（事件 227）

每条链接一条 20 字节记录，写在**顶层**（通道段之前即可），FL 会按 controller 重排：

```python
import struct
rec = struct.pack("<HHHHHHHHI",
    0, 0,                  # 0-5  reserved
    auto_clip_iid,         # 2-3  controller = 自动化片段（通道）iid
    0,                     # 4-7  旧 parameter_data / destination_data，新版恒 0（照抄旧文档会连错）
    param_id,              # 8-9  参数 id
    target_channel_iid,    # 10-11 模块 id（普通通道填通道 iid）
    8, 0,                  # 12-15
    469)                   # 16-19 魔数 0x1D5
events.append(Ev(227, rec))
```

| 参数 id | 含义 |
|---|---|
| `0` | 通道音量（CC7） |
| `1` | 通道声像（CC10） |
| `4` | 通道音高 |
| `5` | 速度（模块 id 填 `0x4000`） |
| `0x8000 \| n` | 插件参数 n |

**先判断"这条 CC 值不值得建自动化"**：把极值事件与音符区间求交——
`CC=0` 从不落在发声音符内部 → 它没有听感作用，**不要建**（CC11 反例见 `references/flp-pitfalls.md` §E7）。
片段名必须等于它真正驱动的东西。

**自动化载荷（`234`）三条铁律**：第 8 字节写 `0`；点用 RDP 简化到 ≤100 个
（>4 KB 会被截断，曲线只画开头；容差别放到 0.3 以上，否则方波台阶被压成长斜坡）；
坐标单位是 **beat**，写入前 `pos / PPQ`（写成 tick 会让 9 小节变 900 小节）。

**变速 MIDI**：`len(tempos) > 1` 时会额外生成一条 **tempo 自动化片段**
（参数 id `5`，模块 `0x4000`，片段名 `AUTO 速度`），点按"台阶"写：每个变速点写两条
`(t, 旧值)`、`(t, 新值)`。值映射默认线性 **`[10,522] BPM ↔ [0,1]`**（FL 的 tempo 旋钮量程；实测 `v=0.5→266`、`v=1.0→522`），
超出就调 `TEMPO_RANGE="lo,hi"`；`TEMPO_AUTO=0` 可关掉。

**验证**（两步都要）：
1. `python scripts/inspect_links.py out.flp` → 打印 `源片段 -> 目标通道 :: 参数`，核对分布；
2. FL 里双击自动化片段 → 编辑器底部「**目标链接**」必须显示 `<通道名> - 通道音量 / 通道声像调整`。

> 「目标链接」面板只有 FL 2021+ 有。落在 20.8 上时退回：`inspect_links` 核参数 +
> 让 FL 另存一份再解析（FL 会重写 227，语义不变说明它认了这个关系），并在交付说明里
> 如实写「未做界面级确认」。

### 7. 验证（必跑）
```bash
python scripts/validate_flp.py out.flp     # 播放列表/音符/滑音/微调/FLEX/标记/227 分布，末行 OK
python scripts/inspect_links.py out.flp    # 链接解码：源 -> 目标 :: 参数
```
再加一次目视：打开 → 每行最后一个片段是否在小节处结束 → 抽查 2–3 条自动化片段的「目标链接」
与曲线形状（淡入/门限是否与原 MIDI 一致）。

> `pyflp` 是可选项，不是门禁：它只吃平铺格式，且新 Python 上常直接抛异常。
> `validate_flp.py` 已覆盖结构检查，pyflp 挂了就跳过并注明。

### 8. 收尾三件事（不做会"看起来像 bug"）

1. **混音器不要"改"，要整段取自空工程**：模板混音器带着自己的插入状态（0 音量/静音/锁定/硬打声像），
   逐字段修补永远补不完。`template.py` 会自动找 `…/FL Studio*/Data/Templates/Empty/Empty.flp`，
   也可用 `MIXER_REF=` 指定；找不到才退回"参考工程混音器 + sanitize"。
2. **循环/时间选择**：事件 **217**（两个 u32 tick）随模板序言带进来，删掉，否则播放列表多一条循环括号。
3. **切段位移**：切点直接写进 `sections=`；第一段起点必须钉 0，标记 `max(0, tick)` 钳位。
   切段一变，**Pattern 数/自动化片段数都会变**，别拿旧数字断言。

完整清单见 `references/flp-pitfalls.md` §J。

## 脚本

| 文件 | 用途 |
|---|---|
| `scripts/flp/rawflp.py` | 事件级读写：`parse_events`（自动展开 255 容器）/ `build_flp` |
| `scripts/flp/template.py` | 从参考工程抽骨架 + 自动定位空工程混音器 |
| `scripts/flp/midi_model.py` | MIDI → 音符/CC/弯音模型（扫全轨取速度、丢空轨） |
| `scripts/flp/build_flp.py` | 主构建器（段落表/自动切段、切片、滑音、FLEX 替换、227 链接、元数据） |
| `scripts/flp/gm.py` | GM 音色名 + 通道配色 |
| `scripts/validate_flp.py` | 结构校验（长度、滑音、微调、FLEX、标记、链接分布） |
| `scripts/inspect_links.py` | 把 227 解码成「源片段 → 目标通道 + 参数」 |
| `scripts/gui/cu.py` | 合成鼠标/键盘（仅在用户同意代劳时用） |
| `scripts/gui/typepath.py` | 只打 ASCII 路径再回车（绕开中文输入法） |

构建示例：
```bash
NO_COLOR=1 TARGET_PPQ=96 python -c "
import sys; sys.path.insert(0,'scripts/flp'); import build_flp
SEC=[('Intro',0,2),('A',2,10),('B',10,19),('Outro',19,21)]
build_flp.build('song.mid','out.flp', sections=SEC, title='曲名', flex_ref='ref_with_flex.flp')"
```
不给 `sections` 就自动推导并打印；链接默认写入（`LINK_AUTO=0` 关掉）。

常用环境开关：`TARGET_PPQ` `PPQ_FORCE` `FLEX_REF` `FLP_REF` `MIXER_REF` `LINK_AUTO` `NO_AUTO`
`NO_AUTO_ITEMS` `AUTO_FIELDS` `SENTINEL` `LIMIT_CLIPS` `DROP_LAST` `PATLEN_ZERO` `FL21`
`USE_MARKERS`（0 = 忽略 MIDI marker）`REPORT`（0 = 不写报告）`STRICT_NOTES`（0 = 对账不一致只告警）。

## GUI 实操要点

- FL **单实例**（20.8 与 21+ 不能同时开）：先 `tasklist | grep -i fl64`，占用中就先问一句。
- 关闭用 `WM_CLOSE` / Alt+F4；问是否保存时选「否」，**不要 taskkill**。
- **坐标别靠眼睛估**：截图会被缩放。要精确位置就 `EnumChildWindows` + `GetWindowRect` 拿控件矩形，
  或给截图加标尺；悬停看提示条是第二条防线。
- 布局因人而异：先用整屏截图确认行位置，再点；播放列表的行命中常偏一行。
- **打开自动化编辑器**：双击播放列表左侧那行的**轨道头**最稳；双击片段本体常只选中不打开，
  `F7` 打开的是**钢琴卷帘**（自动化通道的钢琴卷帘只显示事件块，不是曲线）。
- **通道机架/钢琴卷帘是独立顶层窗口**，对主窗口 `PrintWindow` 会拍到旧像素 → 要整屏 BitBlt。
- `F5/F6` 这类快捷键要先让主窗口拿到焦点（先点一下空白处）。
- 打字前 `Ctrl+Space` 关输入法；只打 ASCII 路径。

## 详细资料

- `references/flp-pitfalls.md` — 全部踩坑（现象 → 根因 → 结论），含 227 解码取证、255 容器格式、跨版本坑；
- `references/example-delivery.md` — 一份真实交付的规格与验收清单，用来对照"做到什么程度算完成"。
