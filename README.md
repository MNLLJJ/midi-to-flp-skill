# midi-to-flp

把 MIDI 直接编译成 FL Studio 工程（`.flp`），不走手工操作：分段切片、FLEX 音色、弯音转滑音、
自动化片段与 227 链接，全部由脚本生成，附带离线校验器。

> A Python toolkit that compiles MIDI into FL Studio projects: section-sliced patterns,
> FLEX presets, pitch-bend → slide notes, automation clips with working links, plus an
> offline validator. Written by reverse-engineering FLP files, one byte at a time.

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
| 混音器 | 整段取自 FL 的空工程，避免 0 音量/静音/硬打声像的坑 |
| 校验 | `validate_flp.py` 检查片段长度、滑音、FLEX、标记、链接分布；`inspect_links.py` 解码 227 |

## 快速开始

```bash
pip install mido            # 唯一的第三方依赖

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

不给 `sections` 时用 `auto_sections()` 自动提案并打印，**请人工核对**后再定稿。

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
scripts/flp/rawflp.py         事件级读写（自动展开 255 容器）
scripts/flp/template.py       抽骨架 + 自动定位空工程混音器
scripts/flp/midi_model.py     MIDI → 音符/CC/弯音
scripts/flp/build_flp.py      主构建器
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
