# aiwei

中文文档的写作风格检查器：主要找出 Markdown 排版痕迹，兼查常见套话。

aiwei 按一套固定规则，检查中文文档里的三类问题，给出 0–100 的指数，并说明每一处该怎么改：

1. **排版痕迹**：加粗太密、`- **标签：**` 式列表、破折号和表情符号标题、`## 写在最后` 这类固定小节。这是它最拿手的部分。
2. **套话**：`综上所述`、`希望对你有所帮助`、`好的！`、`赋能` 一类的固定说法。
3. **模板句式**：`不仅仅是……更是……`、`扮演着重要的角色` 等。

同样的输入总是得到同样的结果，所以它可以放进 CI，在 PR 里直接标出问题行。

**状态：早期版本（v0.1）。** 盲测显示它抓得到常见的排版痕迹，但抓不到用词自然的 AI 文字，详见[评测](#评测)。把它当作排版和套话的检查器，不要当作 AI 检测器。

```text
$ aiwei examples/ai.md examples/human.md
examples/ai.md  AI 味 100/100 浓重（492 字符，24 处）
  3:1     [opening-era] 「在当今软件快速迭代的时代」
          用宏大的时代背景开头，正事迟迟不出场。改法：删掉这句，直接从具体的问题或事实写起。
  3:26    [opening-hook] 「你是否曾经想过」
          用设问句开场，是模板化的钩子。改法：直接说你要讲的事，或者先给结论。
  7:11    [template-role] 「扮演着至关重要的角色」
          “扮演着重要角色”“发挥着关键作用”说了等于没说。改法：写清楚它具体做了什么。
  ……（省略 21 处）

examples/human.md  AI 味 0/100 清爽（411 字符，0 处）
```

[examples/ai.md](examples/ai.md) 和 [examples/human.md](examples/human.md) 写的是同一件事，一篇是典型的模型腔，一篇是平实的写法。两篇都是为演示专门编写的，所以分数很极端，不代表真实文章的分布，真实情况见[评测](#评测)。

## 和 Humanizer-zh 这类技能有什么不同

[Humanizer-zh](https://github.com/op7418/Humanizer-zh) 这类技能是写给模型的提示词：让模型自己判断哪里有 AI 味，再自己改写。改写的效果不错，但判断靠模型，每次结果不一样，也给不出一个能对比的数字。

aiwei 只做判断，而且用确定的规则：

- 每次结果都一样，可以写进 CI，在 PR 里直接标出问题行。
- 给出分数，改前改后能对比。
- 不联网，不调用任何模型，只需要 Python 3.8+ 自带的标准库。

两者可以配合：用 Humanizer-zh 或者你自己改写，用 aiwei 验收。

## 快速开始

不用安装，下载仓库后直接运行：

```bash
python skills/aiwei/scripts/aiwei.py 文章.md
```

也可以用 pip 安装：

```bash
pip install aiwei
aiwei 文章.md docs/
```

传入目录时，会检查其中所有的 `.md`、`.markdown`、`.mdx` 和 `.txt` 文件。

| 参数 | 作用 |
| --- | --- |
| `-` | 从标准输入读取 |
| `--format json` | 输出 JSON，方便脚本处理 |
| `--format github` | 输出 GitHub Actions 注释，问题会标在 PR 的对应行上 |
| `--fail-above 40` | 任一文件超过 40 分时，退出码为 1 |
| `--disable hedge,format-dash` | 关闭指定规则或整个类别 |
| `--list-rules` | 列出全部规则和例子 |

退出码：0 表示正常，1 表示有文件超过 `--fail-above`，2 表示参数错误或文件读不了。

## 在 AI 编程工具里使用

支持 Agent Skills 的工具（Claude Code、Codex、Cursor、Gemini CLI 等）可以这样安装：

```bash
npx skills add shed100/aiwei
```

Claude Code 也可以作为插件安装：

```text
/plugin marketplace add shed100/aiwei
/plugin install aiwei@aiwei
```

装好以后，对 AI 说“帮我把这篇文章的 AI 味去掉”。它会先用 aiwei 检查，再逐条改写，改完再查一遍，最后告诉你改前和改后的分数。

不想用安装命令，也可以把 `skills/aiwei` 整个文件夹复制到 `~/.claude/skills/` 下。

## 在 GitHub Actions 里使用

```yaml
name: 中文文风检查
on: [pull_request]

jobs:
  aiwei:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
      - uses: shed100/aiwei@v0.1.0
        with:
          paths: README.md docs
          fail-above: "40"
```

| 输入 | 默认值 | 说明 |
| --- | --- | --- |
| `paths` | `.` | 要检查的文件或目录，空格分隔 |
| `fail-above` | `60` | 任一文件的指数超过这个分数时，检查失败 |
| `disable` | 空 | 要关闭的规则或类别，逗号分隔 |

## 规则

目前有 13 类、46 条规则。运行 `aiwei --list-rules` 可以看到每一条的说明、改法和例子。

| 类别 | 例子 |
| --- | --- |
| 套话开头 `opening` | `在当今数字化飞速发展的时代`、`随着人工智能的不断发展`、`你是否曾经想过` |
| 套话收尾 `closing` | `综上所述`、`希望这篇文章对你有所帮助`、`让我们携手共创美好未来` |
| 客服腔 `assistant` | `好的！`、`作为一个AI语言模型`、`以下是我为您整理的要点` |
| 空转提示语 `filler` | `值得注意的是`、`众所周知`、`需要指出的是` |
| 空洞大词 `buzzword` | `至关重要`、`不可或缺`、`一站式`、`深入探讨` |
| 互联网黑话 `jargon` | `赋能`、`抓手`、`闭环`、`底层逻辑` |
| 夸张拔高 `hype` | `革命性`、`颠覆性`、`重新定义` |
| 模板句式 `template` | `不仅仅是……更是……`、`扮演着重要的角色`、`更高效、更可靠、更安全` |
| 翻译腔 `translationese` | `通过……，我们可以……`、`极大地提升` |
| 过度含糊 `hedge` | `在一定程度上`、`某种意义上来说` |
| 连接词堆砌 `connective` | 句首的 `首先，`、`其次，`、`此外，`、`然而，` 用得太密 |
| 模糊归因 `source` | `有研究表明`、`业内专家认为` |
| 格式痕迹 `format` | 破折号太多、加粗太密、`- **标签：** 说明` 式列表、用表情符号开头的列表 |

每条规则的权重是 1 到 3。权重 1 是人也常写的说法，权重 3 几乎只出现在聊天机器人的回复里。连接词、破折号、加粗这类人也常用的写法按密度判断，只有用得太多才会提示，而且只标出超出的部分。

## 评分

AI 味指数由每千字符的加权命中数换算而来：

```text
指数 = 100 × (1 − e^(−每千字符加权命中数 / 15))
```

不足 500 字符的短文按 500 字符计算，避免两三句话就得出极端的分数。

| 指数 | 0–19 | 20–39 | 40–59 | 60–100 |
| --- | --- | --- | --- | --- |
| 等级 | 清爽 | 轻微 | 明显 | 浓重 |

## 跳过检查

代码块、行内代码、链接地址、HTML 标签和文件开头的 YAML front matter 不参与检查。确实要保留的句子，可以用 HTML 注释跳过：

```markdown
<!-- aiwei-disable-next-line -->
这一行不检查。

这一行也不检查。<!-- aiwei-disable-line -->

<!-- aiwei-disable jargon,hype -->
这一段不检查互联网黑话和夸张拔高。
<!-- aiwei-enable -->
```

注释里写规则名或类别名，多个用逗号分隔；不写表示全部规则。

## 评测

2026 年 12 月做过两轮测试。样本都不是我写的，评测脚本和样本说明见下文。

**第一轮（盲测）**：规则写完之后才找样本。真人文本 13 篇，是 2022 年前后的中文技术文档（ES6 教程、技术周刊等）；AI 文本 20 篇，由一个没看过规则的 AI 代理按默认文风写成。

**第二轮（留出集）**：读了第一轮的 AI 文本，照着它们的句式增加了 11 条规则。为了避免拿答案考试，另找一个代理写了 20 篇新的 AI 文本，再补 15 篇真人文本，只测一次，测完不再调规则。

| 40 分线 | 真人被误报 | AI 被检出 |
| --- | --- | --- |
| 第一轮，35 条规则 | 0/13 | 9/20 |
| 第一轮样本，加规则后（已见过答案，不算数） | 0/13 | 14/20 |
| 第二轮留出集，35 条规则 | 0/15 | 8/20 |
| 第二轮留出集，46 条规则 | 0/15 | 8/20 |

20 分线上，留出集的检出从 9/20 变成 10/20。

结论：

- 误报很少。真人文本基本都是 0 分，偶尔被误报的是文中真正用了加粗的技术名词。
- 漏检严重。在没见过的新样本上，`--fail-above 40` 只能抓到 8/20，新增的规则几乎没有提升。
- 检出主要来自排版规则（`- **标签：**` 列表和加粗）。用词自然的连续段落，aiwei 基本判断不出来。
- 关键词规则很难追上新一代模型的文风，这是这种做法本身的局限。
- 样本量小，真人样本只有技术文档，体裁偏窄。这些数字只能当参考。

所以现在更适合把 aiwei 当作 Markdown 排版和套话检查器，在 CI 里用来拦截明显的模型腔，不要指望它发现所有 AI 写的文字。

## 它做不到什么

- 它不判断文章是不是 AI 写的。人写的稿子也会命中规则，AI 写的稿子也可能得零分。请不要用这个分数去评判别人有没有用 AI。
- 它不能帮你通过论文的 AIGC 检测，也不是为此设计的。
- 规则只看字面，不理解上下文。专业术语可能被误报，比如 `闭环控制` 已经排除，但不可能覆盖所有领域。遇到误报，可以用上面的注释跳过，也欢迎提 issue。

## 参与贡献

规则都写在 [`skills/aiwei/scripts/aiwei.py`](skills/aiwei/scripts/aiwei.py) 的 `RULE_SPECS` 里。每条规则要带至少一个应该命中的例子（`examples`）和一个不该命中的反例（`counter`），测试会逐条检查：

```bash
python -m unittest discover -s tests
```

误报比漏报更招人烦。拿不准的写法宁可不加，或者给权重 1 并按密度判断。

## English

aiwei is a deterministic linter for AI-sounding Chinese prose. It flags stock openings and closings, empty buzzwords, corporate jargon, template sentence patterns, chatbot leftovers and formatting tics such as dense bold text or em dashes, then scores each file from 0 to 100. It needs only the Python 3.8+ standard library, works offline, and ships as a CLI, a GitHub Action and an Agent Skill. The score measures writing style. It does not detect whether a text was written by AI. This is an early version: in a blind test it caught 9 of 20 AI-written samples at a threshold of 40 with no false positives on 13 human-written docs, and most hits came from Markdown formatting rules rather than phrase rules.

## 许可证

[MIT](LICENSE)
