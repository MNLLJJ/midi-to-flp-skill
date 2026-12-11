# midi-to-flp-skill

把 MIDI 直接编译成 FL Studio 工程（`.flp`），不走手工操作：分段切片、FLEX 音色、弯音转滑音、
自动化片段与 227 链接，全部由脚本生成，附带离线校验器。

> A Python toolkit that compiles MIDI into FL Studio projects: section-sliced patterns,
> FLEX presets, pitch-bend → slide notes, automation clips with working links, plus an
> offline validator. Written by reverse-engineering FLP files, one byte at a time.

## 两步就能用起来（把下面两段直接丢给你的 AI）

这个仓库本身是一个 **agent skill**（`SKILL.md` + `scripts/`）。你不用手动读代码，
把提示词复制给支持 skills 的 AI（WorkBuddy / Claude Code 等），让它自己装、自己跑。

### ① 让 AI 把它装到你的环境

```text
请把 https://github.com/MNLLJJ/midi-to-flp-skill 安装成你的技能，步骤：
1) clone 到你的 skills 目录（WorkBuddy 是 ~/.workbuddy/skills/midi-to-flp-skill，
   其他 agent 按你自己的约定放，并确认能被技能加载器识别）；
2) 运行 python scripts/check_env.py；缺 mido 就 pip install mido（Python 3.10+，
   3.10/3.13/3.14/3.15 均已实测）。不要安装 PyFLP——它不是依赖，且在新 Python 上会报错；
3) 确认本机装了 FL Studio，报告版本（20.8 / 21+ / 2026 都行），
   并说明这个技能不需要你自带骨架工程——它会从 FL 安装目录自动找；
4) 拿我给的任意一个 .flp（或你找一个）跑一次 scripts/validate_flp.py，
   确认脚本能正常工作；
5) 装好后告诉我：技能名、触发词、以及第 4 步的输出。
```

### ② 让它用这个技能做工程

```text
用 midi-to-flp-skill 技能把 <path/to/song.mid> 转成 FL 工程，要求：
- 分段：<按 Intro/A/B/.../Outro 切；或"你先自动提案，我确认后再定稿">；
- 音色：FLEX，按 FL 导入 MIDI 的 GM 默认映射（需要指定时我另外给）；
- 弯音：转成滑音音符（半音台阶），不要把弯音烘进微调；
- 自动化：CC7/CC10 生成片段并连到对应通道，没有听感作用的 CC 不要建；
- 混音器：用 FL 空工程的状态，别继承模板的静音/音量；
- 输出到 <out.flp>，然后跑 scripts/validate_flp.py 和 scripts/inspect_links.py，
  把两条命令的输出和最终 MD5 贴给我。
```

> 卡住时让它先读 `SKILL.md` 的「跨版本兼容矩阵」和 `references/flp-pitfalls.md`——
> 那里面写着哪些字段会让 FL 20.8 直接报「包含无效数据」、自动化为什么只有首尾两点之类的坑。

## 它解决什么

FL 的 FLP 格式没有公开文档，第三方库（PyFLP / JsFLP）的字段定义在较新版本上已经不对。
这个仓库里的每条结论都是**实测**出来的：造最小工程 → 让 FL 打开 → 看现象 → 改一处 → 再看。
踩坑记录在 [`references/flp-pitfalls.md`](references/flp-pitfalls.md)，一份完整交付的规格与验收清单在
[`references/example-delivery.md`](references/example-delivery.md)。

## 能力

| 能力 | 说明 |
|---|---|
| 分段切片 | 按小节把一首曲子切成 Intro/A…/Outro，每段一个 pattern 片段 + 段落标记；可自动提案 |
| FLEX 音色 | 从任意由 FL 导出的工程里搬 `213` 状态块，16 个通道一次替换 |
| 弯音 | 按半音台阶聚合成 FL 滑音音符（不烘微调，避免音不准） |
| 自动化 | CC7/CC10 → 音量/声像片段，自动写 227 链接（FL 21+ 可核对「目标链接」） |
| 变速 | MIDI 的 tempo map → FL 的 tempo 自动化片段（参数 5 / 模块 0x4000），台阶式还原 |
| 混音器 | 整段取自 FL 的空工程，避免 0 音量/静音/硬打声像的坑 |
| 校验 | `validate_flp.py` 检查片段长度、滑音、FLEX、标记、链接分布；`inspect_links.py` 解码 227 |

## 环境要求（实测矩阵）

| 组件 | 要求 | 实测结果（2026-12-11） |
|---|---|---|
| Python | **3.10+** | 3.10.11 / 3.13.14 / 3.14.10 / 3.15.2 **全部通过**：同一份 MIDI 构建出 241 音符、5 通道、16 Pattern、4 标记，产出字节数一致 |
| mido | **>= 1.2.10**（`pip install mido`） | 1.3.3 在四个版本上均通过；3.14 上 pip 曾解析到 1.2.10，同样通过 |
| FL Studio | 20.8 / 21+ / 2026 任一 | 用来取骨架、打开产出；**构建本身不启动 FL** |
| PyFLP | **不需要，别装** | 2.2.1 只在 3.10 能解析（7 通道/16 Pattern）；3.13/3.14/3.15 直接 `TypeError: EventEnum has no members`，且不认 PPQ 480 |

先跑一次自检（约 10 秒，不启动 FL）：

```bash
python scripts/check_env.py
# Python : 3.13.14 (ok)
# mido   : 1.3.3
# FL     : FL Studio 20, FL Studio 2026
# skeleton: .../scripts/ref/FL 20.8.4.flp
# smoke  : ok (8/8 notes, 1 channels, PPQ 96)
# READY
```

`check_env.py` 会现场生成一个 8 音符的 MIDI，走完整的「解析 → 构建 → 校验」链路：缺 mido、
Python 过旧、骨架读不到、音符对账不一致，都会直接指出原因并以非零码退出。`--json` 便于 CI。

> **关于 PyFLP**：技能里的 `rawflp.py` / `validate_flp.py` 是纯标准库实现，核心路径没有
> `import pyflp`。PyFLP 只出现在旧调查脚本和文档的“第三方库字段可能错”案例里；
> 它只吃平铺格式、不认 FL 2026 的 255 容器，在新 Python 上因 `EventEnum` 直接失败。
> 新人**不要**为了“完整环境”去装它。

## 快速开始

```bash
pip install mido            # 唯一的第三方依赖
python scripts/check_env.py # 先确认环境（不启动 FL）

# 1) 构建（骨架会自动从你的 FL 安装目录里找，见下）
NO_COLOR=1 TARGET_PPQ=96 python -c "
import sys; sys.path.insert(0,'scripts/flp'); import build_flp
SEC=[('Intro',0,2),('A',2,10),('B',10,19),('Outro',19,21)]
build_flp.build('song.mid','out.flp', sections=SEC, title='曲名')"

# 2) 校验
python scripts/validate_flp.py out.flp     # 末行应为 OK
python scripts/inspect_links.py out.flp    # 链接解码：源 -> 目标 :: 参数
```

**骨架工程是自动找的**，顺序：`FLP_REF` 环境变量 → 仓库自带的 `scripts/ref/*.flp`（若存在）→
你机器上 FL 安装目录里第一个"有生成器通道 + 有自动化通道"的模板（优先通道数少的，
通常是 `Data/Templates/Advanced/Electronic/Drum & Bass.flp`）。混音器永远单独取自
`Data/Templates/Empty/Empty.flp`。想指定自己的工程：`FLP_REF=/path/to/song.flp`；
想强制走自动发现：`SKELETON=auto`。

不给 `sections` 时用 `auto_sections()` 自动提案并打印，**请人工核对**后再定稿（`sections` 一律是 0 基小节号）。

### 两个常用开关

**变速 MIDI**：检测到多个 `set_tempo` 时会自动生成一条 `AUTO 速度` 片段（227 参数 `5` / 模块 `0x4000`），
按台阶还原。值映射是 FL 的 tempo 旋钮量程 `[10,522] BPM ↔ [0,1]`：

```bash
TEMPO_RANGE="10,522"   # 换量程（曲子速度超出 10..522 时用）
TEMPO_AUTO=0           # 关掉 tempo 自动化，只保留首个速度
```

**FLEX 音色**：参考工程默认按通道顺序套用，**不是同一份 MIDI 生成参考工程时必须显式点名**，
否则会把预设装到错的轨道上（典型症状：钢琴轨变成鼓组或 BooBass）：

```python
build_flp.build('song.mid', 'out.flp', flex_ref='ref_with_flex.flp',
                flex_map={0: 'Acoustic Piano', 1: 'Acoustic Piano'})   # 按 213 里的预设名挑块
```

构建时会打印 `flex NN <通道名> -> <预设名>` 对照表，并对"旋律轨拿到 *Kit* 预设 / 鼓轨拿到旋律预设"告警。

## 版本兼容

| 项 | FL 20.8 | FL 21+ / 2026 |
|---|---|---|
| 打开本项目生成的文件 | ✅ | ✅ |
| 「目标链接」界面核对 | ❌ 无此面板（用 `inspect_links.py` 代替） | ✅ |
| 自动化曲线渲染 | ✅ | ✅ |

生成文件同时兼容两边，规则见 `SKILL.md` 的「跨版本兼容矩阵」。
FL 20.8 与 21+ **共用单实例锁**，不能同时运行。

## 目录

```
SKILL.md                      agent skill 说明（工作流、铁律、兼容矩阵）
references/flp-pitfalls.md    全部踩坑：现象 → 根因 → 结论
references/example-delivery.md 一份真实交付的规格与验收清单
references/handover.md        交接文档：当前状态、复现命令、已知限制
scripts/flp/rawflp.py         事件级读写（自动展开 255 容器）
scripts/flp/template.py       抽骨架 + 自动定位空工程混音器
scripts/flp/midi_model.py     MIDI → 音符/CC/弯音
scripts/flp/build_flp.py      主构建器
scripts/check_env.py          环境自检（Python/mido/FL/骨架/构建链路）
scripts/validate_flp.py       结构校验
scripts/inspect_links.py      227 链接解码
scripts/gui/                  合成鼠标键盘（仅在用户同意代劳时用）
```

## 注意

- **不附带任何 FL／Image-Line 的文件**，也不需要：骨架和混音器都在运行时从你的 FL 安装目录里取
  （模板 → 结构原型，`Templates/Empty/Empty.flp` → 混音器），可用 `FLP_REF` / `MIXER_REF` 覆盖。
- FLEX 音色必须来自**真实工程的状态块**——只改预设名字符串不会改变声音。
- 本项目与 Image-Line 无关，FL Studio 是 Image-Line 的商标。

## License

MIT（见 `LICENSE`）。代码可自由使用；文档里的实测结论欢迎引用并附回链。
