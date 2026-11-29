# 交接文档：MIDI → FL Studio 工程（FLP）

> 最后更新：2026-11-28 21:45（GMT+8）
> 目的：让下一位接手者（人或 agent）在不重走弯路的前提下继续推进。
> **当前状态：两首交付物已验收（FL 2026 + FL 20.8 双端通过），技能已开源，开发暂停。**

---

## 0. 一分钟速览

| 我要… | 去哪 |
|---|---|
| 直接用工具 | `~/.workbuddy/skills/midi-to-flp-skill/`（技能本体）；GitHub：https://github.com/MNLLJJ/midi-to-flp-skill |
| 改构建器 | 技能里的 `scripts/flp/build_flp.py`（权威版本），项目 `flp_build/tools/` 是它的镜像 |
| 复现交付物 | §4 的命令 |
| 查某个症状 | `references/flp-pitfalls.md`（现象 → 根因 → 结论），索引见 §7 |
| 看还差什么 | §6 已知限制 / 待办 |

## 1. 交付物

| 文件 | 大小 | MD5 | 说明 |
|---|---|---|---|
| `output/ラズベリー（覆盆子） - MIDI to FLP.flp` | 375,122 B | `068f7b1b…` | 主文件，16 FLEX + 5 自动化 + 83 Pattern + 7342 音符 + 561 滑音 + 8 标记 |
| `output/ラズベリー（覆盆子） - MIDI to FLP (副本).flp` | 375,122 B | `068f7b1b…` | 同内容副本 |
| `output/ラズベリー（覆盆子） - MIDI to FLP (弯音自动化版).flp` | 475,156 B | `668af382…` | 旧版（弯音用自动化），**充当 FLEX 状态块参考**，勿删 |
| `spaces/2026_11_28_07-49-02/out/情绪回收站.flp` | 242,461 B | `c61c0c78…` | 第二首：16 FLEX + 2 自动化（E/F 段音量）+ 45 Pattern + 2532 音符 + 8 标记 |

验收记录：

- **FL 2026（26.1.4）**：两首都正常打开；自动化曲线形状与长度正确（见 §3.3）；
- **FL 20.8.4**：两首都正常打开，不再报「包含无效数据」；
- `validate_flp.py` 两首均 `OK: structure looks sane`。

## 2. 代码地图

### 2.1 技能（权威版本，已开源）

```
~/.workbuddy/skills/midi-to-flp-skill/
  SKILL.md                    工作流 / 跨版本矩阵 / GUI 实操要点
  README.md                   给使用者的说明 + 两段可直接复制的提示词
  references/flp-pitfalls.md  全部踩坑（A–J）
  references/example-delivery.md  一份完整交付的规格与验收清单
  scripts/flp/rawflp.py       事件级读写（自动展开 255 容器）
  scripts/flp/template.py     抽骨架 + 自动定位空工程混音器
  scripts/flp/midi_model.py   MIDI → 音符/CC/弯音
  scripts/flp/build_flp.py    主构建器
  scripts/flp/gm.py           GM 音色名 + 配色
  scripts/validate_flp.py     结构校验（出包必跑）
  scripts/inspect_links.py    227 解码：源 → 目标 :: 参数
  scripts/gui/{cu,typepath}.py  合成键鼠（仅在需要点界面时用）
  scripts/ref/FL 20.8.4.flp   可选骨架（.gitignore 排除，不随仓库分发）
```

### 2.2 项目（开发现场）

```
WorkBuddy/2026-11-27-18-36-58/
  flp_build/tools/*.py        技能脚本的镜像（改动请以技能为准，再同步过来）
  flp_build/ref/              FL 20.8.4.flp + 两个 .fst
  docs/PITFALLS.md            与技能 references/flp-pitfalls.md 同源
  docs/HANDOVER.md            本文件
  output/*.flp                交付物
```

第二首的生成脚本在 `WorkBuddy/spaces/2026_11_28_07-49-02/build_emotion.py`
（`SKILL` 常量指向技能目录，`SECTIONS` 是它的段落表）。

## 3. 关键结论速查

### 3.1 跨版本兼容矩阵（踩过的硬坑）

| 项 | FL 20.8 | FL 21+ / 2026 | 生成时的选择 |
|---|---|---|---|
| 自动化通道块的 `41/48/104/50/170/51` | **报「包含无效数据」直接退出** | 可有可无 | **不写**（`AUTO_FIELDS=1` 才写） |
| `234` 载荷第 8 字节 | 0 | 0 | 写 `0`（写 1 会退化成只画首尾两点） |
| `234` 点坐标单位 | beat | beat | 写入前 `pos / PPQ` |
| 播放列表轨道数 | 1000 | 500 | 写 500，两边都能读 |
| 文件布局 | 平铺 | 平铺 / 255 容器 | 写平铺 |

### 3.2 自动化链接（227）

```
u16 0 | u16 controller=自动化通道iid | u16 旧param(0) | u16 旧dest(0)
| u16 参数id | u16 模块id | u16 8 | u16 0 | u32 469
```

参数 id：`0` 通道音量 / `1` 通道声像 / `4` 通道音高 / `5` 速度（模块填 `0x4000`）/ `0x8000|n` 插件参数。
**验证只能看界面**：FL 对 227 只照抄不校验，双击片段看「目标链接」（2021+ 才有该面板）。

### 3.3 自动化曲线的三条铁律

1. 第 8 字节 `0`；
2. 点用 RDP 简化到 ≤100 点（>4 KB 会被截断；但容差别超过 0.3，否则方波台阶会被压成长斜坡——这坑让曲线"看起来形状不对"）；
3. 坐标是 **beat**，不是 tick（写 tick 会让 9 小节变 900 小节）。

判据：编辑器标尺 `1, 2, 3…`（步长 1）= 小节；`1, 65, 129…`（步长 64）= 已经几百小节，单位错了。

### 3.4 其他易错点

- 播放列表片段：长度要**同时**写在 `+8` 和 `+28`（都是整数 tick），否则 FL 把 `+28` 的浮点比特当长度 → "几百万小节"；
- 混音器：整段取自 `Templates/Empty/Empty.flp`，别逐字段修补；
- 骨架自带的 `227` / `217` 必须在载入时剥掉，否则混进一批指向不存在通道的假链接；
- FLEX：只改 `213` 里的预设名字符串不会改变声音，参数才是声音。

## 4. 复现命令

```bash
# 第一首（ラズベリー）
cd WorkBuddy/2026-11-27-18-36-58/flp_build
NO_COLOR=1 TARGET_PPQ=96 \
FLEX_REF="../output/ラズベリー（覆盆子） - MIDI to FLP (弯音自动化版).flp" \
python -c "
import sys; sys.path.insert(0,'tools'); import build_flp
build_flp.build(r'C:\Users\114514\Downloads\ラズベリー（覆盆子）.mid',
                r'..\output\ラズベリー（覆盆子） - MIDI to FLP.flp',
                sections=build_flp.SECTIONS, shift_to_zero=True)"
cp "../output/ラズベリー（覆盆子） - MIDI to FLP.flp" "../output/ラズベリー（覆盆子） - MIDI to FLP (副本).flp"

# 第二首（情绪回收站）
cd WorkBuddy/spaces/2026_11_28_07-49-02 && python build_emotion.py

# 校验（两首都要跑）
python ~/.workbuddy/skills/midi-to-flp-skill/scripts/validate_flp.py <out.flp>   # 末行 OK
python ~/.workbuddy/skills/midi-to-flp-skill/scripts/inspect_links.py <out.flp>  # 链接分布
```

环境开关：`TARGET_PPQ` `FLEX_REF` `FLP_REF` `MIXER_REF` `LINK_AUTO` `NO_AUTO`
`NO_AUTO_ITEMS` `AUTO_FIELDS` `SENTINEL` `LIMIT_CLIPS` `DROP_LAST` `PATLEN_ZERO` `FL21` `SKELETON`

## 5. 仓库与发布

| 项 | 值 |
|---|---|
| GitHub | https://github.com/MNLLJJ/midi-to-flp-skill （public，MIT） |
| 分支 / HEAD | `main` / `fb6d943` |
| 提交身份 | `MNLLJJ <MNLLJJ@users.noreply.github.com>`（历史已改写，旧的 `WorkBuddy` 作者已不存在） |
| 不分发 | `scripts/ref/*.flp`（Image-Line 工厂内容），已 `.gitignore`；骨架改为运行时从 FL 安装目录自动发现 |
| 本地项目仓库 | `WorkBuddy/2026-11-27-18-36-58`（`master`，未发布，作者同样是 MNLLJJ） |

## 6. 已知限制 / 待办

1. **静态 CC7 不建片段**：无变化的通道音量仍是 FL 默认 100%，相对"有片段的通道"会偏响。
   想做更准：给每个通道写一条起始静态值（两点的片段），参数仍是 0。
2. **变速已支持**：tempo map → `AUTO 速度` 自动化片段（参数 5 / 模块 0x4000），
   值映射是 FL 的 tempo 旋钮量程 `[10,522] BPM ↔ [0,1]`（`TEMPO_RANGE` 可改）。
3. **只有 20.8 与 2026 实测过**，FL 21/2022/2024 未验证（跨版本矩阵是按事件格式推的）。
4. **FLEX 预设必须来自真实工程**：仓库不带状态块，用户需自己有导出过 FLEX 通道的 `.flp` 当 `FLEX_REF`。
5. **自动化点数上限 100**：复杂 CC 曲线会被简化（≥1/16 的门限能保住，更细的会丢）。
6. **分段表仍是人工判定**：`auto_sections()` 只是提案（52 小节曲子上与手工判定差 4 处）。

## 7. 坑索引（`references/flp-pitfalls.md`）

| 段 | 主题 |
|---|---|
| A | 播放列表片段长度（`+8`/`+28`）、轨道色、已排除的干扰项 |
| B | FLEX 音色：只改名字没用、正路是让 FL 自己生成、`.flexpack` 不可直接用 |
| C | 滑音音符（flags 0x4008、半音台阶、长度上限） |
| D | 骨架/模板抽取 |
| E | 227 链接（结构、参数 id、取证、位置）＋ E8 载荷三铁律 ＋ E9 跨版本字段禁忌 |
| F | GUI 自动化（截图、合成点击、独立窗口） |
| G | 自动化片段人工对照表（兜底） |
| H | 出包校验清单 |
| I | FL 21+ 的 255 容器格式 |
| J | 混音器 / 播放列表杂项（空工程、循环选择、切段点、微调策略） |

## 8. 环境注意事项

- 本机装了 **FL 20.8.4** 与 **FL 2026（26.1.4）**，两者**共用单实例锁**，先 `tasklist | grep -i fl64`。
- 用户实际使用版本是 2026；交付前至少要在 2026 里打开确认一次。
- FL 打开我们生成的文件后会认为"已修改"，关闭时问是否保存 → 选「否」，**不要 taskkill**。
- 中文输入法会劫持键盘：打字前 `Ctrl+Space`，或用 `typepath.py` 只打 ASCII 路径。
- 截图：主窗口 `PrintWindow` 可以，但通道机架/钢琴卷帘是**独立顶层窗口**，要整屏 BitBlt。
- 打开自动化编辑器：双击播放列表左侧**轨道头**最稳；`F7` 打开的是钢琴卷帘（不是曲线）。
