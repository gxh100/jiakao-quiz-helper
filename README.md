# 驾考答题助手（jiakao-quiz-helper）

一个运行在 Windows 上的**驾考科目一答题与检索助手**：通过 adb 截取安卓手机屏幕，用系统自带 OCR 识别题目，在本地题库中模糊检索答案，并自动点击手机上的对应选项；本地题库没有的题，还可以通过**联网检索（Bing / DuckDuckGo / SearXNG）** 或**可选的 OpenAI 兼容大模型接口**进行查询。

> 适用场景：科目一模拟考试、练习刷题、题库检索学习。全部核心功能只依赖 Python 标准库，本地记录不上传云端；请遵守考试规则，不要将自动化工具用于任何正式考试或作弊行为。

## 功能特性

- **识题并自动作答**：截屏 → Windows OCR → 解析题干/选项/坐标 → 题库检索 → 点击正确选项 → 校验对错。
- **只查答案**：只显示答案和速记，不点击手机，适合理清思路或人工核对。
- **本地题库模糊检索**：内置精简科目一题库 4922 题；题干与选项双向模糊匹配，自动适配 App 打乱的选项顺序。
- **记录学习与纠错**：记录已见题目、作答事件与轮次；被 App 解析页判定答错时自动纠正正确答案，下次优先使用。
- **联网检索兜底**：题库与记录都未命中时，可自动检索网页参考，并尝试提取“答案：B”等明确结论；提供 `lookup` 纯文本检索命令和 Python 接口。
- **可选 AI 查询接口**：配置 DeepSeek 等任意 OpenAI 兼容服务的 API Key 后，未收录的题可由大模型直接作答。
- **桌面悬浮按钮**：置顶小窗，三个按钮 / 快捷键（`Enter/F9` 作答、`F8` 只查答案、`F7` 联网搜题）。
- **安全策略**：图片题歧义、相同题干多个不同答案时**拒绝乱猜、不自动点击**；联网结果默认只作参考（`auto_click=false`）。
- **详细文档**：手机 USB/无线连接、配置项、数据格式、联网/AI 接口、故障排查全部在 `docs/`。
- **离线测试**：28 项单元测试（解析、题库、记录、联网解析、AI mock、引擎离线流程），不依赖手机和外网。

## 快速开始

### 1. 环境要求

| 项目 | 要求 |
| --- | --- |
| 系统 | Windows 10 / 11（需要系统自带中文 OCR：`Windows.Media.Ocr`） |
| Python | 3.10 及以上；桌面窗口需带 tkinter（官方 Python 安装包默认包含） |
| 手机 | 安卓手机，开启开发者选项与 USB 调试；数据线或同一 Wi-Fi |
| adb | scrcpy 或 Android platform-tools 中的 `adb.exe`（程序可自动寻找常见路径） |

### 2. 获取代码

```bat
git clone https://github.com/gxh100/jiakao-quiz-helper.git
cd jiakao-quiz-helper
```

不需要安装第三方 Python 包（`requirements` 为空）。可选配置：

```bat
copy config.example.json config.json
```

> 不创建 `config.json` 也能运行，程序使用内置默认值。`config.json` 和 `records/` 已被 `.gitignore` 忽略。

### 3. 连接手机

1. 手机 **设置 → 关于手机** 连点“版本号”开启开发者选项；
2. 开发者选项里打开 **USB 调试**（部分品牌还需“USB 调试（安全设置）/USB 安装”）；
3. 数据线连接电脑，手机弹窗勾选“一律允许”并确定；
4. 电脑执行 `adb devices`，看到 `<序列号> device` 即连接成功。

完整的 USB / 无线调试（Android 11+ 配对码）、各品牌注意事项与 scrcpy 投屏见 **[docs/手机连接与使用指南.md](docs/手机连接与使用指南.md)**。

### 4. 运行

```bat
:: 只读识别：当前手机屏幕是什么题、答案是什么（不点击）
python quiz.py check

:: 识别并自动点击作答
python quiz.py answer

:: 连续自动作答，直到考试结束或遇到需要人工确认的题
python quiz.py watch

:: 查看作答记录
python quiz.py status
```

### 5. 桌面快捷按钮（推荐日常使用）

```bat
python scripts\setup_shortcut.py
```

自动寻找带 tkinter 的 `pythonw.exe`，在桌面创建“**驾考答题助手**”快捷方式。双击后的置顶窗口：

| 操作 | 作用 |
| --- | --- |
| **识题并作答**（`Enter` / `F9`） | 识别当前题目 → 查本地题库/记录，未命中时联网检索 → 自动点击并校验 |
| **只查答案**（`F8`） | 只显示答案与速记，不点击手机 |
| **联网搜题**（`F7`） | 忽略本地题库，强制联网检索当前题目，仅展示参考，不点击 |

## 联网检索与 AI 接口

本地题库没有收录的题，有两种查询方式：

### 1) 网页检索（默认开启，无需 Key）

按 `online.providers` 顺序请求 `bing` → `duckduckgo` → `searxng`，从结果摘要中提取明确答案（如“答案：B”“正确答案：正确”），拿不到明确结论时如实返回参考条目而不乱猜。配置了 SearXNG 可填 `online.searxng_url`。

```bat
:: 对当前手机屏幕强制联网检索（不点击）
python quiz.py webcheck

:: 纯文本检索，不依赖手机
python quiz.py lookup "驾驶机动车在道路上违反道路交通安全法的行为，属于什么行为？" --options "A=违章行为|B=违法行为|C=过失行为|D=违规行为"
```

### 2) AI 查询（可选，OpenAI 兼容接口）

设置环境变量后自动生效（默认 DeepSeek，可在 `online.ai` 改为任意 OpenAI 兼容服务）：

```bat
set QUIZ_AI_API_KEY=sk-xxxxxxxxxxxxxxxx
python quiz.py webcheck
```

也可以作为 Python 接口调用：

```python
from core.config import load_config
from core.online import lookup_online

cfg = load_config()
res = lookup_online("题干文字", {"A": "选项一", "B": "选项二", "C": "选项三", "D": "选项四"}, cfg)
print(res["suggested_letter"], res["suggested_text"], res["confidence"])
```

字段定义、AI 提示词协议、SearXNG 配置和完整 JSON 示例见 **[docs/联网检索与接口.md](docs/联网检索与接口.md)**。

## 命令一览

| 命令 | 说明 |
| --- | --- |
| `python quiz.py check` | 截屏识别当前题目并给出答案（不点击）。本地未命中会尝试联网参考 |
| `python quiz.py answer` | 识别、查答案并自动点击；图片题歧义时跳过 |
| `python quiz.py watch [--max N]` | 连续自动作答，遇到不确定/非题目页停止 |
| `python quiz.py webcheck [--no-ai]` | 强制联网检索当前屏幕题目（不点击） |
| `python quiz.py lookup ["题干"] [--options "A=..|B=.."] [--no-ai]` | 文本检索接口；省略题干则抓取当前手机屏幕 |
| `python quiz.py status` | 查看轮次与做题统计 |
| `python quiz.py new-round` | 手动开始新一轮记录 |
| `python scripts/build_bank.py 原始题库.jsonl` | 重建 `data/bank.jsonl` |
| `python scripts/setup_shortcut.py` | 创建桌面快捷方式 |

`--json` 是全局参数，写在子命令之前：`python quiz.py --json check`。所有命令失败时也会输出含 `ok:false` / `message` 的 JSON，便于脚本或界面集成。

## 项目结构

```
jiakao-quiz-helper/
├─ quiz.py                 命令行入口
├─ gui.py                  tkinter 悬浮置顶小窗
├─ config.example.json     配置示例（复制为 config.json 使用；config.json 不入库）
├─ core/
│  ├─ config.py            配置合并、adb 路径与设备自动发现
│  ├─ device.py            adb 截屏 / tap / swipe
│  ├─ parser.py            OCR 行结果 → 题目结构、选项坐标、页面类型
│  ├─ bank.py              本地题库模糊检索、答案映射、歧义判定
│  ├─ records.py           题目缓存 / 作答事件 / 轮次 / 截图
│  ├─ online.py            网页检索、答案提取、AI 接口
│  └─ engine.py            抓屏 → 解析 → 检索 → 点击 → 校验主流程
├─ tools/winocr.ps1        Windows OCR 脚本
├─ scripts/
│  ├─ build_bank.py        完整题库 → 精简 bank.jsonl
│  └─ setup_shortcut.py    创建 Windows 快捷方式（ctypes COM）
├─ data/
│  ├─ bank.jsonl           精简科目一题库（4922 题，约 5.3 MB）
│  └─ README.md            题库来源、版权与替换说明
├─ docs/
│  ├─ 手机连接与使用指南.md
│  ├─ 配置说明.md
│  ├─ 联网检索与接口.md
│  ├─ 架构与数据格式.md
│  └─ 常见问题与故障排查.md
├─ tests/                  离线单元测试（unittest）
├─ LICENSE                 MIT（代码与文档；data/ 数据除外）
└─ .gitignore              忽略 config.json、records/、本地归档等
```

## 配置要点

完整说明见 [docs/配置说明.md](docs/配置说明.md)。最常用的几项：

```json
{
  "adb_path": "",
  "device_serial": "",
  "auto_answer_image": true,
  "online": {
    "enabled": true,
    "auto_click": false,
    "ai": { "model": "deepseek-chat" }
  }
}
```

- `adb_path` / `device_serial` 留空时自动发现；多台设备才需要指定 `device_serial`。
- `auto_answer_image=false`：任何疑似图片题都只给答案、不点击（更保守）。
- `online.enabled=false`：完全离线，不发起任何联网请求。
- `online.auto_click=true`（默认 `false`）：允许把联网/AI 建议自动点击，**有答错风险**，按需开启。
- API Key 推荐通过环境变量 `QUIZ_AI_API_KEY` 提供，不要写进提交的文件。

## 测试

```bat
python -m unittest discover -s tests -v
```

28 项测试全部离线运行，覆盖：

- `tests/test_core.py`：OCR 解析（题目/暂停/结束/解析页）、题库相似度与选项乱序映射、冲突歧义、记录持久化、配置合并；
- `tests/test_online.py`：Bing/DuckDuckGo HTML 解析、答案投票提取、OpenAI 兼容接口（本地 mock HTTP）、联网兜底编排；
- `tests/test_engine_offline.py`：只查不点、自动点击并校验、解析页纠错、联网参考不点击、联网自动点击、暂停恢复、`webcheck`。

## 工作原理与安全策略

1. **截屏与 OCR**：`adb exec-out screencap -p` 获取 PNG；`tools/winocr.ps1` 调用系统 OCR（`zh-Hans-CN`）输出带坐标的文字行。
2. **解析**：`core/parser.py` 依据底部题号/计数、题型标签与 A/B/C/D 行，切分题干与选项；OCR 漏字母时按缩进分组恢复。
3. **检索**：按题干相似度 + 选项文本匹配数打分；按**答案文本**映射到当前屏幕的选项字母（不依赖题库字母顺序）。
4. **歧义保护**：相同题干多个不同答案（常见于“这个标志是何含义？”类图片题）、近似题干多版本且选项未完全匹配、答案匹配度不足时，标记 `no_answer` 并给出参考，**绝不自动点击**。
5. **点击与校验**：点击对应选项行坐标；答对通常自动进入下一题；答错进入解析页时读取 App 的“正确答案 X”并纠正本地记录；无法确认时提示人工核对。
6. **联网兜底**：仅在本地题库与记录均未命中时触发（`webcheck`/`lookup` 可强制），结果默认仅展示参考，不自动点击。

更详细的流程图、评分公式、数据结构（题库字段、记录 JSONL 格式、OCR 脚本协议）见 **[docs/架构与数据格式.md](docs/架构与数据格式.md)**。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [手机连接与使用指南](docs/手机连接与使用指南.md) | USB 有线连接、无线调试配对、品牌注意事项、scrcpy、快捷按钮与命令用法、连接问题速查 |
| [配置说明](docs/配置说明.md) | 全部配置字段默认值与示例、AI Key 环境变量、离线/联网配置示例 |
| [联网检索与接口](docs/联网检索与接口.md) | 触发时机、检索源解析规则、答案投票、AI 接口协议、JSON 返回结构、Python API |
| [架构与数据格式](docs/架构与数据格式.md) | 数据流图、模块职责、页面类型、解析细节、题库格式、记录格式、性能 |
| [常见问题与故障排查](docs/常见问题与故障排查.md) | adb/OCR/点击失败、未确定答案、答错处理、记录清理、隐私与测试 |

## 数据与免责声明

- **代码与文档**：MIT 许可证（见 `LICENSE`）。
- **题库数据 `data/bank.jsonl`**：来自公开渠道的驾考学习资料整理，仅用于个人学习、研究与检索演示，**不适用 MIT 许可证**，版权归原权利人。若权利人认为内容不当，请通过 Issues 联系删除。详见 [`data/README.md`](data/README.md)。
- 本工具通过 Windows OCR 识别屏幕文字，受字体、反光、广告弹窗影响可能识别错误；本地题库与联网/AI 结果均可能出错，请以官方题库与现行交通法规为准。
- 请仅在科目一模拟练习、刷题复习等合规场景使用；**禁止**用于正式考试作弊或任何违法违规用途。使用本工具产生的一切后果由使用者自行承担。
