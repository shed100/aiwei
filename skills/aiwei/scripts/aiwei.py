#!/usr/bin/env python3
"""aiwei：检查中文文本里的 AI 味。

按固定规则找出套话、空洞大词、模板句式、客服腔和格式痕迹，并给出 0-100 的
AI 味指数。同样的输入总是得到同样的结果。只需要 Python 3.8+ 标准库。

A deterministic linter for AI-sounding Chinese prose.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Sequence, Set, TextIO, Tuple

__version__ = "0.1.0"

CATEGORIES = {
    "opening": "套话开头",
    "closing": "套话收尾",
    "assistant": "客服腔",
    "filler": "空转提示语",
    "buzzword": "空洞大词",
    "jargon": "互联网黑话",
    "hype": "夸张拔高",
    "template": "模板句式",
    "translationese": "翻译腔",
    "hedge": "过度含糊",
    "connective": "连接词堆砌",
    "source": "模糊归因",
    "format": "格式痕迹",
}

# ---------------------------------------------------------------------------
# 规则
# ---------------------------------------------------------------------------
# 写规则时的约定：
# - weight：1 表示人也常写，堆在一起才说明问题；2 表示明显的模板化表达；
#   3 表示几乎只出现在聊天机器人的回复里。
# - per_1k：按密度判断。每千字符允许出现这么多次（短文按 500 字符算），
#   只报告超出的部分。
# - examples 必须命中这条规则，counter 必须不命中，tests/ 会逐条检查。
# - 只想标出匹配的一部分时，用命名分组 (?P<hit>...)。

_S = r"[^。！？!?\n]"  # 同一句之内的任意字符
_C = r"[^，。！？；,!?;\n]"  # 同一分句之内的任意字符

RULE_SPECS = [
    # 套话开头 ---------------------------------------------------------------
    dict(
        id="opening-era",
        category="opening",
        weight=2,
        pattern=r"在(?:当今|如今|当下|现今)" + _S + r"{0,24}?(?:时代|社会|世界|背景下|环境下)"
        r"|在(?:今天)?这个" + _S + r"{0,12}?时代",
        message="用宏大的时代背景开头，正事迟迟不出场",
        suggestion="删掉这句，直接从具体的问题或事实写起",
        examples=["在当今数字化飞速发展的时代，测试变得越来越重要。", "在这个信息爆炸的时代，我们需要学会筛选。"],
        counter=["现在的手机已经很便宜了。", "在这个项目的背景下，我们选了 Go。"],
    ),
    dict(
        id="opening-trend",
        category="opening",
        weight=2,
        pattern=r"随着" + _C + r"{1,24}?(?:不断|快速|飞速|迅猛|迅速|日益|持续|蓬勃)?(?:发展|进步|普及|演进|兴起)",
        message="“随着……的发展”是最常见的模板开头",
        suggestion="直接写发生了什么变化，最好带上时间或数字",
        examples=["随着人工智能技术的飞速发展，越来越多的公司开始使用大模型。", "随着互联网的普及，获取信息变得容易。"],
        counter=["随着气温下降，湖面结了冰。"],
    ),
    dict(
        id="opening-hook",
        category="opening",
        weight=2,
        pattern=r"(?:你|您)(?:是否|有没有)(?:曾经|也)?(?:想过|好奇过|遇到过|思考过|纠结过)",
        message="用设问句开场，是模板化的钩子",
        suggestion="直接说你要讲的事，或者先给结论",
        examples=["你是否曾经想过，为什么代码总是出错？", "你有没有遇到过这样的情况："],
        counter=["你有没有带伞？", "你是否同意这个方案？"],
    ),
    # 套话收尾 ---------------------------------------------------------------
    dict(
        id="closing-summary",
        category="closing",
        weight=1,
        pattern=r"(?:^|(?<=[。！？!?]))[ \t]*(?P<hit>综上所述|总而言之|总的来说|总结一下|总结来说|一言以蔽之|总之(?=[，,])|简而言之)",
        flags=re.M,
        message="用“综上所述”一类的话收尾，常常只是把前文再说一遍",
        suggestion="结尾只是重复前文的话就删掉；要总结，就给出新的判断或下一步",
        examples=["综上所述，测试很重要。", "总的来说，这个方案可行。"],
        counter=["他总结了一下午的会议纪要。"],
    ),
    dict(
        id="closing-helpful",
        category="closing",
        weight=3,
        pattern=r"希望" + _S + r"{0,16}?(?:对(?:你|您|大家)(?:有所|能有|有)?(?:帮助|启发|用)"
        r"|能(?:够)?帮(?:到|助)(?:你|您|大家))",
        message="聊天机器人式的结尾客套",
        suggestion="删掉，文章写完就结束",
        examples=["希望这篇文章能对你有所帮助！", "希望以上内容能帮到你。", "希望对大家有用。"],
        counter=["希望他能来帮我搬家。", "希望明天别下雨。"],
    ),
    dict(
        id="closing-questions",
        category="closing",
        weight=3,
        pattern=r"如果(?:你|您)(?:还)?有(?:任何|其他|更多)(?:的)?(?:问题|疑问|需要|想法)"
        r"|随时(?:告诉|联系|问|找)(?:我|我们)",
        message="客服式的结尾邀请",
        suggestion="删掉；真想收集反馈，就写清楚具体渠道",
        examples=["如果你有任何问题，欢迎在评论区留言。", "有需要请随时联系我。"],
        counter=["如果你有时间，来一趟。"],
    ),
    dict(
        id="closing-slogan",
        category="closing",
        weight=2,
        pattern=r"让我们(?:携手|共同)|携手共(?:创|建|进)|共创(?:美好|更好的?)?未来|未来可期|未来已来|拭目以待",
        message="口号式结尾",
        suggestion="删掉口号，用一句具体的事实或下一步计划收尾",
        examples=["让我们携手共创美好未来！", "未来可期。", "让我们拭目以待。"],
        counter=["让我们一起看看日志。", "未来三天有雨。"],
    ),
    # 客服腔 -----------------------------------------------------------------
    dict(
        id="assistant-identity",
        category="assistant",
        weight=3,
        pattern=r"作为一(?:个|名|款)(?:AI|人工智能|大语言模型|语言模型|大模型|智能助手)",
        flags=re.I,
        message="模型自报身份，是直接复制回复留下的痕迹",
        suggestion="删掉整句",
        examples=["作为一个AI语言模型，我无法访问实时数据。", "作为一个人工智能助手，我建议你先备份。"],
        counter=["作为一名工程师，我更看重可维护性。"],
    ),
    dict(
        id="assistant-reply",
        category="assistant",
        weight=3,
        pattern=r"^[ \t>]*(?P<hit>(?:好的|当然(?:可以|了)?|没问题|很高兴(?:为(?:你|您))?(?:回答|解答|帮忙)?)[！!，,。])",
        flags=re.M,
        message="以“好的！”“当然可以，”开头，是复制聊天回复留下的痕迹",
        suggestion="删掉这句开场白，从正文开始",
        examples=["好的！下面是修改后的版本。", "当然可以，这里有三个方法。"],
        counter=["他说好的，然后走了。", "“好的，”她回答。"],
    ),
    dict(
        id="assistant-for-you",
        category="assistant",
        weight=2,
        pattern=r"(?:为|给)(?:你|您)(?:整理|总结|梳理|汇总|生成|列出)(?:了|好了|出)?",
        message="“为您整理了……”是助手回复的口吻",
        suggestion="删掉这层包装，直接给内容",
        examples=["以下是我为您整理的要点：", "我给你总结了几条建议。"],
        counter=["我给你写了封信。", "她为你准备的生日礼物到了。"],
    ),
    dict(
        id="assistant-list-intro",
        category="assistant",
        weight=1,
        pattern=r"(?:^|(?<=[。！？!?：:]))[ \t]*(?P<hit>以下是(?:一些|几个|几种|几点|详细的|具体的))",
        flags=re.M,
        message="“以下是一些……：”是模型引出列表的固定句式",
        suggestion="删掉引导句，或者说清这些条目是怎么挑出来的",
        examples=["以下是一些实用的建议：", "好的！以下是几个常见的原因："],
        counter=["以下是安装步骤：", "下面是一些例子。"],
    ),
    # 空转提示语 -------------------------------------------------------------
    dict(
        id="filler-notable",
        category="filler",
        weight=2,
        pattern=r"值得(?:注意|一提|关注|强调|指出)的是|毋庸置疑|不可否认的是|众所周知",
        message="提示语本身不提供信息",
        suggestion="删掉提示语，直接说后面的内容；真重要的事放到段首",
        examples=["值得注意的是，这个方法有局限。", "众所周知，Python 很流行。"],
        counter=["这件事值得注意。", "这个结论不可否认。"],
    ),
    dict(
        id="filler-note",
        category="filler",
        weight=1,
        pattern=r"需要(?:注意|指出|强调|说明)的是|不难(?:看出|发现)",
        message="提示语本身不提供信息",
        suggestion="删掉提示语，或者改成“注意：”",
        examples=["需要注意的是，接口有频率限制。", "不难看出，这个设计有问题。"],
        counter=["有几处需要注意。"],
    ),
    # 空洞大词 ---------------------------------------------------------------
    dict(
        id="buzzword-empty",
        category="buzzword",
        weight=2,
        pattern=r"至关重要|不可或缺|举足轻重|重中之重|意义(?:重大|深远)"
        r"|具有(?:重要|深远|重大|非凡)(?:的)?(?:意义|价值|影响)|深远(?:的)?影响"
        r"|全方位|多维度|多层次|深度融合|无缝(?:衔接|集成|对接|连接)|一站式",
        message="空洞的大词，读者得不到具体信息",
        suggestion="说清楚具体重要在哪：省了多少时间，避免了什么问题",
        examples=["测试在开发中至关重要。", "我们提供一站式解决方案。", "这项实践具有深远意义。"],
        counter=["这个开关很重要。", "这块屏幕没有缝隙。"],
    ),
    dict(
        id="buzzword-deep",
        category="buzzword",
        weight=2,
        pattern=r"深入(?:探讨|剖析|挖掘|解读)|全面(?:解析|剖析|解读)",
        message="“深入探讨”“全面解析”是空洞的标题腔",
        suggestion="直接写讨论了什么，或者删掉这几个字",
        examples=["本文将深入探讨缓存的设计。", "全面解析 HTTP/3"],
        counter=["深入理解计算机系统", "他深入山区调研。"],
    ),
    # 互联网黑话 -------------------------------------------------------------
    dict(
        id="jargon",
        category="jargon",
        weight=2,
        pattern=r"赋能|抓手|闭环(?!控制|系统|增益|反馈|传递)|拉通|颗粒度|底层逻辑|顶层设计|组合拳"
        r"|打通" + _C + r"{0,4}?(?:壁垒|链路|孤岛)|降本增效|沉淀(?:下来|经验|能力|方法)",
        message="互联网黑话，听起来专业，信息量很低",
        suggestion="换成直白的说法，比如把“赋能业务”改成具体帮业务做了什么",
        examples=["用数据赋能业务。", "找到增长的抓手。", "形成质量闭环。"],
        counter=["采用闭环控制系统。", "这块石头的颗粒很粗。"],
    ),
    # 夸张拔高 ---------------------------------------------------------------
    dict(
        id="hype",
        category="hype",
        weight=2,
        pattern=r"革命性|颠覆性|划时代|里程碑式|前所未有|史无前例|开创性|改变游戏规则"
        r"|游戏规则(?:的)?改变者|重新定义",
        message="夸张拔高，缺少证据",
        suggestion="用数据或对比说明到底好在哪；没有数据就降低语气",
        examples=["这是一项革命性的技术。", "它将重新定义编程。"],
        counter=["这是第一次尝试。", "我们重新定了一下时间。"],
    ),
    # 模板句式 ---------------------------------------------------------------
    dict(
        id="template-not-only",
        category="template",
        weight=2,
        pattern=r"不(?:仅仅|仅|只)是" + _S + r"{1,24}?更是",
        message="“不仅仅是……更是……”是模型最爱的拔高句式",
        suggestion="只说一个确切的点，删掉拔高的后半句",
        examples=["这不仅仅是一个工具，更是一种思维方式。"],
        counter=["他不仅是老师，也是朋友。"],
    ),
    dict(
        id="template-journey",
        category="template",
        weight=2,
        pattern=r"(?:踏上|开启)" + _S + r"{0,12}?(?:旅程|征程|之旅|篇章|新纪元)"
        r"|揭开" + _S + r"{0,12}?面纱|探索" + _S + r"{0,12}?(?:奥秘|奥妙)"
        r"|一场" + _S + r"{0,12}?(?:盛宴|革命|变革)",
        message="文艺腔的套话",
        suggestion="换成平实的说法，或者直接删掉",
        examples=["让我们踏上学习之旅。", "揭开大模型的神秘面纱", "开启全新篇章", "一场视觉盛宴"],
        counter=["我们开启了服务器。", "这是一场雨。"],
    ),
    dict(
        id="template-role",
        category="template",
        weight=2,
        pattern=r"扮演(?:着)?" + _S + r"{0,10}?(?:重要|关键|核心|不可或缺)(?:的)?角色"
        r"|(?:发挥|起)(?:着|到了?)" + _S + r"{0,6}?(?:重要|关键|核心|不可替代|决定性)(?:的)?作用",
        message="“扮演着重要角色”“发挥着关键作用”说了等于没说",
        suggestion="写清楚它具体做了什么",
        examples=["测试扮演着至关重要的角色。", "缓存发挥着关键作用。", "起到了重要作用"],
        counter=["他在剧中扮演医生。", "这个药起作用了。"],
    ),
    dict(
        id="template-wave",
        category="template",
        weight=2,
        pattern=r"(?:时代|科技|数字化|技术|改革|智能化)(?:的)?浪潮|浪潮之巅|大势所趋",
        message="“时代浪潮”一类的宏大比喻",
        suggestion="删掉比喻，写具体发生了什么",
        examples=["在数字化浪潮中，企业必须转型。", "这是大势所趋。"],
        counter=["海上的浪潮很大。"],
    ),
    dict(
        id="cliche",
        category="template",
        weight=1,
        pattern=r"双刃剑|(?:并不|并非|不)是万能的|并非万能|得力助手|不容忽视|如虎添翼|日新月异|层出不穷|应运而生|与时俱进",
        message="现成的套语，读者会一眼带过",
        suggestion="换成这件事自己的具体说法",
        examples=["AI 是一把双刃剑。", "新工具层出不穷。", "AI 并不是万能的。"],
        counter=["这把剑两面都有刃。"],
    ),
    dict(
        id="template-triple",
        category="template",
        weight=2,
        pattern=r"更[一-鿿]{1,3}、更[一-鿿]{1,3}(?:、|和|与|且)更[一-鿿]{1,3}",
        message="“更 A、更 B、更 C”式的三连排比",
        suggestion="只留最重要的一个，并用事实说明",
        examples=["让开发更高效、更可靠、更安全。"],
        counter=["比以前更快、更稳。"],
    ),
    dict(
        id="template-from-to",
        category="template",
        weight=2,
        pattern=r"从" + _C + r"{1,12}?到" + _C + r"{1,12}?[，,][ \t]*再到",
        message="“从 A 到 B，再到 C”式的铺排",
        suggestion="挑一个具体场景写清楚，比铺排更有说服力",
        examples=["从需求分析到编码实现，再到测试上线，每一步都很重要。"],
        counter=["从北京到上海要五个小时。"],
    ),
    dict(
        id="template-not-but",
        category="template",
        weight=1,
        per_1k=2,
        pattern=r"不是" + _S + r"{1,20}?而是",
        message="“不是……而是……”用得太多，读起来像在反复纠正读者",
        suggestion="直接说“是什么”，去掉一部分否定铺垫",
        examples=["这不是甲而是乙。那不是丙而是丁。它不是戊而是己。"],
        counter=["问题不是速度，而是内存。"],
    ),
    dict(
        id="template-whether",
        category="template",
        weight=1,
        per_1k=2,
        pattern=r"无论(?:是)?" + _S + r"{1,20}?还是" + _S + r"{1,20}?[，,]" + _S + r"{0,8}?都",
        message="“无论是……还是……，都……”用得太多",
        suggestion="具体说明适用的情况，少用这种全覆盖的句式",
        examples=["无论是新手还是老手，都能上手。无论是大公司还是小团队，都适用。无论是前端还是后端，都需要。"],
        counter=["无论是新手还是老手，都能上手。"],
    ),
    # 翻译腔 -----------------------------------------------------------------
    dict(
        id="translationese-through",
        category="translationese",
        weight=1,
        per_1k=2,
        pattern=r"通过" + _C + r"{1,30}?[，,][ \t]*(?:我们|你|您|用户|开发者|大家)(?:可以|能够|就能|能|将)",
        message="“通过……，我们可以……”是常见的翻译腔",
        suggestion="直接写“用 X 可以……”，或者把主语换成真正做事的人",
        examples=["通过使用缓存，我们可以减少延迟。通过拆分模块，我们可以提高复用。通过编写测试，我们可以发现问题。"],
        counter=["通过使用缓存，我们可以减少延迟。"],
    ),
    dict(
        id="adverb-inflate",
        category="translationese",
        weight=1,
        pattern=r"(?:极大|大大|显著|有效|充分)地?(?:提升|提高|改善|增强|降低|促进|推动|优化|减少)"
        r"|深刻地?(?:改变|影响|重塑)",
        message="“极大地提升”“有效降低”这类副词让句子更虚",
        suggestion="去掉副词，用数字说明变化有多大",
        examples=["这能极大地提升开发效率。", "运动可以显著改善睡眠。", "大模型正在深刻地改变工作方式。"],
        counter=["这次优化让速度提升了一倍。", "效果很显著。"],
    ),
    # 过度含糊 ---------------------------------------------------------------
    dict(
        id="hedge",
        category="hedge",
        weight=1,
        per_1k=3,
        pattern=r"在一定程度上|某种程度上|从某种意义上(?:说|来说|讲)?|可以说|或许|也许",
        message="含糊的限定词太多，读者抓不住你的判断",
        suggestion="能确定的就直接说；不确定的，说明不确定在哪",
        examples=["这或许可以说在一定程度上有效，某种程度上也许可行。"],
        counter=["这或许是个办法。"],
    ),
    # 以下规则来自对 20 篇 AI 文本（ai/）的观察，评测见 README ------------------
    dict(
        id="closing-fromnow",
        category="closing",
        weight=2,
        pattern=r"从(?:今天|今晚|今日|现在|此刻|当下|这一刻)(?:起|开始)[，,]",
        message="用“从今天开始，……”的鼓励收尾",
        suggestion="删掉，或者换成一个具体的下一步",
        examples=["从今晚开始，试着早十分钟放下手机。", "从现在开始，站起来动一动吧。", "从今天开始，哪怕只迈出一小步，也是进步。"],
        counter=["从今天开始放假。", "从现在起每周三发版。"],
    ),
    dict(
        id="heading-closing",
        category="closing",
        weight=2,
        pattern=r"^[ \t]*#{1,6}[ \t]*(?P<hit>写在最后|小结|结语|最后的话|结束语)[ \t]*$",
        flags=re.M,
        message="用“写在最后”“小结”“结语”做标题，是模型文章的固定收尾",
        suggestion="删掉这一节，或者让它承载新的内容",
        examples=["## 写在最后", "## 小结", "## 结语"],
        counter=["## 小结果", "## 总结报告模板"],
    ),
    dict(
        id="heading-boilerplate",
        category="template",
        weight=1,
        per_1k=2,
        pattern=r"^[ \t]*#{2,4}[ \t]*(?P<hit>实用小贴士|实用的建议|使用小建议|使用小贴士|小贴士|温馨提示|风险提示"
        r"|常见的?误区|为什么选择我们|适用人群|核心功能|总结|结论)[ \t]*$",
        flags=re.M,
        message="千篇一律的小节标题",
        suggestion="用这一节真正要讲的内容命名",
        examples=["## 小贴士\n正文。\n## 常见误区\n正文。\n## 适用人群\n正文。"],
        counter=["## 小贴士\n正文。"],
    ),
    dict(
        id="key-point",
        category="template",
        weight=1,
        per_1k=2,
        pattern=r"(?:关键|核心|重点|秘诀|本质|根源)(?:就)?(?:都)?在于|(?:更|最)重要的是|不在于[^。！？\n]{1,30}?[，,]\s*而在于",
        message="“关键在于”“更重要的是”这类拔高句式用得太多",
        suggestion="直接给出那个关键点，不要先宣布它很关键",
        examples=["关键在于坚持。更重要的是行动。"],
        counter=["关键在 A 点。", "这很重要。"],
    ),
    dict(
        id="long-run",
        category="template",
        weight=2,
        pattern=r"(?:是|像)一场(?:长跑|马拉松|持久战|修行|接力)|不是(?:一场)?短跑",
        message="“是一场长跑”式的收尾比喻",
        suggestion="删掉比喻，说具体要坚持多久、做什么",
        examples=["职场不是一场短跑，而是一场长跑。", "理财是一场长跑。", "减肥是一场马拉松。"],
        counter=["他今天跑了一场马拉松。"],
    ),
    dict(
        id="you-will-find",
        category="template",
        weight=1,
        per_1k=2,
        pattern=r"你(?:就)?会(?:发现|感到|看到)|你将(?:发现|看到|收获)",
        message="“你会发现……”是模型最爱的承诺句",
        suggestion="删掉，或者写清楚具体会看到什么变化",
        examples=["你会发现变化。你会发现更轻松。"],
        counter=["你会发现变化。"],
    ),
    dict(
        id="closing-wish",
        category="closing",
        weight=2,
        pattern=r"祝(?:你|您|大家|各位)[^。！？\n]{0,14}?(?:开心|顺利|成功|愉快|满意|满满|收获)",
        message="用祝福语收尾",
        suggestion="删掉，文章写完就结束",
        examples=["祝你在成都玩得开心，吃得满足。", "祝大家学习顺利！", "祝你面试顺利拿到 offer。"],
        counter=["祝融号着陆火星。"],
    ),
    dict(
        id="crowd-often",
        category="hedge",
        weight=1,
        per_1k=3,
        pattern=r"往往|很多人|不少人|许多人",
        message="“很多人”“往往”这类泛指用得太多",
        suggestion="说清是谁、多大比例；没有依据就删掉",
        examples=["很多人会这样。往往如此。"],
        counter=["很多人来了。"],
    ),
    dict(
        id="opening-headache",
        category="opening",
        weight=2,
        pattern=r"令人头疼|让人头疼|头疼的(?:事|问题)|面临(?:着)?(?:一个)?(?:共同的)?(?:难题|挑战)",
        message="用“令人头疼”“面临难题”渲染问题",
        suggestion="直接写问题本身，最好带一个具体场景",
        examples=["孩子写作业拖拉是一件令人头疼的事。", "新人常常会面临一个难题。"],
        counter=["他头疼得厉害。"],
    ),
    dict(
        id="not-but-comma",
        category="template",
        weight=1,
        per_1k=3,
        pattern=r"[，,]而不是",
        message="“……，而不是……”用得太多",
        suggestion="只说“是什么”，省掉被否定的那一半",
        examples=["把它当助手，而不是权威。把它当工具，而不是魔法。"],
        counter=["把它当助手，而不是权威。"],
    ),
    dict(
        id="advice-density",
        category="filler",
        weight=1,
        per_1k=4,
        pattern=r"建议",
        message="“建议”出现得太密，像一份清单式的劝告",
        suggestion="直接写该怎么做，把“建议”去掉",
        examples=["建议早睡。建议少油。建议多喝水。"],
        counter=["建议早睡。"],
    ),
    # 连接词堆砌-------------------------------------------------------------
    dict(
        id="connective-stack",
        category="connective",
        weight=1,
        per_1k=4,
        pattern=r"(?:^|(?<=[。！？；!?;]))[ \t]*(?P<hit>此外|另外|然而|因此|同时|与此同时|不仅如此|除此之外"
        r"|首先|其次|再次|最后|总之|换句话说|简而言之)[，,]",
        flags=re.M,
        message="句首连接词太密，段落像在填模板",
        suggestion="删掉一部分连接词，让句子之间靠内容衔接",
        examples=["首先，打开文件。其次，读取内容。此外，记录日志。然而，要注意编码。因此，先转码。最后，关闭文件。"],
        counter=["首先，打开文件。最后，关闭文件。"],
    ),
    # 模糊归因 ---------------------------------------------------------------
    dict(
        id="source-vague",
        category="source",
        weight=1,
        pattern=r"(?:有|一些|许多|很多|大量|相关|多项|最新|业内|业界)(?:的)?"
        r"(?:研究|调查|数据|统计|专家|学者|报告|人士)(?:表明|显示|指出|发现|证明|认为|称)",
        message="没有出处的权威引用",
        suggestion="写清是谁、哪一年、哪份研究；找不到出处就删掉",
        examples=["有研究表明，测试能减少缺陷。", "业内专家认为，这个方向前景很好。"],
        counter=["谷歌 2023 年的一项研究显示，测试能减少缺陷。"],
    ),
    # 格式痕迹 ---------------------------------------------------------------
    dict(
        id="format-dash",
        category="format",
        weight=1,
        per_1k=3,
        pattern=r"——",
        message="破折号用得太多，是模型文风的明显特征",
        suggestion="多数破折号可以换成逗号、冒号或句号，或者拆成两句",
        examples=["他来了——带着书——还有伞——和一封信。"],
        counter=["他来了——带着书。"],
    ),
    dict(
        id="format-bold",
        category="format",
        weight=1,
        per_1k=5,
        pattern=r"\*\*[^*\n]{1,40}?\*\*",
        message="加粗太密，重点反而不突出",
        suggestion="每段最多留一处加粗，或者全部去掉",
        examples=["**一**和**二**和**三**和**四**。"],
        counter=["这里**很重要**。"],
    ),
    dict(
        id="format-label-list",
        category="format",
        weight=1,
        per_1k=3,
        pattern=r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+\*\*[^*\n]{1,20}?(?:[：:]\*\*|\*\*[ \t]*[：:])",
        flags=re.M,
        message="“- **标签：** 说明”式的列表，是模型最常用的排版",
        suggestion="能写成段落就写成段落；必须用列表时去掉加粗标签",
        examples=["- **快：** 一秒启动\n- **稳：** 不崩溃\n- **省：** 内存少"],
        counter=["- **注意：** 需要 Python 3.8"],
    ),
    dict(
        id="format-emoji",
        category="format",
        weight=1,
        per_1k=2,
        pattern=r"^[ \t]*(?:#{1,6}[ \t]+|(?:[-*+]|\d+[.)])[ \t]+)?"
        r"(?P<hit>[✅❌✔✨🚀💡📌🔥👉⚡🎯📝🌟⭐🔑📊📈🛠🧠💪🎉👍🔍⚠])",
        flags=re.M,
        message="用表情符号当列表或标题的开头",
        suggestion="去掉表情符号",
        examples=["## 🚀 快速开始\n- ✅ 支持 A\n- 💡 小技巧"],
        counter=["## 快速开始\n- 支持 A"],
    ),
]


@dataclass
class Rule:
    id: str
    category: str
    weight: int
    pattern: str
    message: str
    suggestion: str
    examples: Sequence[str]
    counter: Sequence[str]
    per_1k: Optional[float] = None
    flags: int = 0
    regex: "re.Pattern[str]" = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.regex = re.compile(self.pattern, self.flags)

    @property
    def category_name(self) -> str:
        return CATEGORIES[self.category]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "category": self.category,
            "category_name": self.category_name,
            "weight": self.weight,
            "per_1k": self.per_1k,
            "message": self.message,
            "suggestion": self.suggestion,
            "examples": list(self.examples),
            "counter_examples": list(self.counter),
            "pattern": self.pattern,
        }


RULES = [Rule(**spec) for spec in RULE_SPECS]  # type: ignore[arg-type]

# ---------------------------------------------------------------------------
# 检查
# ---------------------------------------------------------------------------

LEVELS = ((60, "浓重"), (40, "明显"), (20, "轻微"), (0, "清爽"))
SCORE_SCALE = 15.0  # 每千字符的加权命中数达到这个值时，指数约为 63
MIN_CHARS = 500  # 短文按这个字数计算密度，避免几句话就打出极端分数


@dataclass
class Finding:
    rule: Rule
    start: int
    end: int
    line: int
    column: int
    text: str
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "rule": self.rule.id,
            "category": self.rule.category,
            "weight": self.rule.weight,
            "line": self.line,
            "column": self.column,
            "text": self.text,
            "message": self.rule.message,
            "suggestion": self.rule.suggestion,
            "note": self.note,
        }


@dataclass
class Report:
    path: str
    chars: int
    findings: List[Finding]
    score: int
    level: str

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "score": self.score,
            "level": self.level,
            "chars": self.chars,
            "findings": [f.to_dict() for f in self.findings],
        }


def _blank(match: "re.Match[str]") -> str:
    """Replace a region with spaces of the same length, keeping line breaks."""
    return re.sub(r"[^\n]", " ", match.group(0))


_FRONT_MATTER = re.compile(r"\A---\n.*?\n(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.S)
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]{0,3}\1[ \t]*$|\Z)", re.S | re.M)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_INLINE_CODE = re.compile(r"(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")
_LINK_TARGET = re.compile(r"\]\([^)\n]*\)")
_URL = re.compile(r"(?:https?|ftp)://[^\s<>\"'　-〿！-／：-＠]+")
_HTML_TAG = re.compile(r"</?[A-Za-z][^>\n]*>")


def mask_code(text: str) -> str:
    """Blank out front matter and code, keeping every offset."""
    for pattern in (_FRONT_MATTER, _FENCE, _INLINE_CODE):
        text = pattern.sub(_blank, text)
    return text


def mask(text: str) -> str:
    """Blank out every Markdown region that is not prose, keeping every offset."""
    text = mask_code(text)
    for pattern in (_HTML_COMMENT, _LINK_TARGET, _URL, _HTML_TAG):
        text = pattern.sub(_blank, text)
    return text


_DIRECTIVE = re.compile(r"<!--\s*aiwei-(disable-next-line|disable-line|disable|enable)\b(.*?)-->")


def parse_directives(text: str) -> List[Set[str]]:
    """Return, for each line, the rule ids or categories switched off there."""
    disabled: List[Set[str]] = []
    region: Set[str] = set()
    pending: Set[str] = set()
    for line in text.split("\n"):
        current = region | pending
        pending = set()
        for match in _DIRECTIVE.finditer(line):
            kind = match.group(1)
            tokens = {t for t in re.split(r"[\s,，]+", match.group(2).strip()) if t} or {"*"}
            if kind == "disable-next-line":
                pending |= tokens
            elif kind == "disable-line":
                current |= tokens
            elif kind == "disable":
                region |= tokens
                current |= tokens
            elif "*" in tokens:
                region = set()
            else:
                region -= tokens
        disabled.append(current)
    return disabled


def _matches(rule: Rule, tokens: Iterable[str]) -> bool:
    return any(t in ("*", rule.id, rule.category) for t in tokens)


def _level(score: int) -> str:
    for threshold, name in LEVELS:
        if score >= threshold:
            return name
    return LEVELS[-1][1]


def check_text(text: str, path: str = "<text>", disable: Iterable[str] = ()) -> Report:
    """Check one document and return its findings and score."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    disable = set(disable)
    # 写在代码里的忽略注释只是示例，不生效。
    per_line = parse_directives(mask_code(text))
    masked = mask(text)
    chars = sum(1 for ch in masked if not ch.isspace())
    line_starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]

    def locate(offset: int) -> Tuple[int, int]:
        line = bisect.bisect_right(line_starts, offset)
        return line, offset - line_starts[line - 1] + 1

    findings: List[Finding] = []
    for rule in RULES:
        if _matches(rule, disable):
            continue
        spans = []
        for match in rule.regex.finditer(masked):
            start, end = match.span("hit") if "hit" in rule.regex.groupindex else match.span()
            if start == end:
                continue
            line, column = locate(start)
            if _matches(rule, per_line[line - 1]):
                continue
            spans.append((start, end, line, column))
        note = ""
        if rule.per_1k is not None:
            allowed = max(1, int(rule.per_1k * max(chars, MIN_CHARS) / 1000))
            if len(spans) <= allowed:
                continue
            note = "全文 {} 次，建议不超过 {} 次".format(len(spans), allowed)
            spans = spans[allowed:]
        for start, end, line, column in spans:
            findings.append(Finding(rule, start, end, line, column, text[start:end], note))

    findings.sort(key=lambda f: (f.start, f.rule.id))
    weighted = sum(f.rule.weight for f in findings)
    density = weighted * 1000.0 / max(chars, MIN_CHARS)
    score = int(round(100 * (1 - math.exp(-density / SCORE_SCALE))))
    return Report(path, chars, findings, score, _level(score))


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------

TEXT_SUFFIXES = {".md", ".markdown", ".mdx", ".txt"}
SKIP_DIRS = {"node_modules", "venv", "__pycache__", "dist", "build", "site-packages"}


class InputError(Exception):
    pass


def _display(path: Path) -> str:
    return path.as_posix()


def iter_inputs(items: Sequence[str]) -> Iterator[Tuple[str, Optional[str], Optional[str]]]:
    """Yield (display path, text, error) for every file named or found in a directory."""
    for item in items:
        if item == "-":
            data = sys.stdin.buffer.read() if sys.stdin is not None else b""
            yield "<stdin>", data.decode("utf-8-sig", errors="replace"), None
            continue
        path = Path(item)
        if path.is_dir():
            for root, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
                for name in sorted(files):
                    child = Path(root) / name
                    if child.suffix.lower() in TEXT_SUFFIXES:
                        yield from _read(child)
        elif path.exists():
            yield from _read(path)
        else:
            yield _display(path), None, "找不到文件或目录"


def _read(path: Path) -> Iterator[Tuple[str, Optional[str], Optional[str]]]:
    try:
        yield _display(path), path.read_text(encoding="utf-8-sig", errors="replace"), None
    except OSError as error:
        yield _display(path), None, error.strerror or str(error)


def _clip(text: str, limit: int = 32) -> str:
    text = text.replace("\n", "⏎")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_text(reports: Sequence[Report], out: TextIO) -> None:
    for report in reports:
        out.write(
            "{}  AI 味 {}/100 {}（{} 字符，{} 处）\n".format(
                report.path, report.score, report.level, report.chars, len(report.findings)
            )
        )
        for f in report.findings:
            note = "（{}）".format(f.note) if f.note else ""
            out.write("  {:<8}[{}] 「{}」{}\n".format("{}:{}".format(f.line, f.column), f.rule.id, _clip(f.text), note))
            out.write("  {:<8}{}。改法：{}。\n".format("", f.rule.message, f.rule.suggestion))
        if report.findings:
            out.write("\n")
    if len(reports) > 1:
        worst = max(reports, key=lambda r: r.score)
        out.write("共检查 {} 个文件，AI 味最重的是 {}（{}/100）\n".format(len(reports), worst.path, worst.score))


def _escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    return _escape_data(value).replace(":", "%3A").replace(",", "%2C")


def render_github(reports: Sequence[Report], out: TextIO) -> None:
    """Print GitHub Actions workflow commands so findings show up on the diff."""
    for report in reports:
        target = "" if report.path == "<stdin>" else "file={},".format(_escape_property(report.path))
        for f in report.findings:
            message = "「{}」{}。改法：{}。{}".format(f.text, f.rule.message, f.rule.suggestion, f.note)
            out.write(
                "::warning {}line={},col={},title={}::{}\n".format(
                    target, f.line, f.column, _escape_property("aiwei " + f.rule.id), _escape_data(message)
                )
            )
        summary = "AI 味 {}/100 {}，{} 处".format(report.score, report.level, len(report.findings))
        out.write("::notice {}title=aiwei::{}\n".format(target, _escape_data(summary)))


def render_rules(fmt: str, out: TextIO) -> None:
    if fmt == "json":
        json.dump([rule.to_dict() for rule in RULES], out, ensure_ascii=False, indent=2)
        out.write("\n")
        return
    for category, name in CATEGORIES.items():
        out.write("{}（{}）\n".format(name, category))
        for rule in (r for r in RULES if r.category == category):
            density = "，按密度：每千字超过 {:g} 次才提示".format(rule.per_1k) if rule.per_1k else ""
            out.write("  {}  权重 {}{}\n".format(rule.id, rule.weight, density))
            out.write("    {}。改法：{}。\n".format(rule.message, rule.suggestion))
            out.write("    例：{}\n".format(_clip(rule.examples[0], 48)))
        out.write("\n")


def _configure_output() -> None:
    """Write UTF-8 when output goes to a pipe or file, unless the user chose an encoding."""
    if os.environ.get("PYTHONIOENCODING"):
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and not stream.isatty():
                stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aiwei",
        description="检查中文文本里的 AI 味：套话、空洞大词、模板句式、客服腔和格式痕迹。",
        epilog="退出码：0 正常；1 有文件超过 --fail-above；2 参数错误或文件读取失败。",
    )
    parser.add_argument("paths", nargs="*", help="要检查的文件或目录；用 - 从标准输入读取")
    parser.add_argument(
        "-f", "--format", choices=("text", "json", "github"), default="text", help="输出格式（默认 text）"
    )
    parser.add_argument("--fail-above", type=int, metavar="分数", help="任一文件的 AI 味指数超过这个分数时，退出码为 1")
    parser.add_argument(
        "--disable", action="append", default=[], metavar="规则", help="关闭规则或类别，逗号分隔，例如 hedge,format-dash"
    )
    parser.add_argument("--list-rules", action="store_true", help="列出全部规则和例子")
    parser.add_argument("--version", action="version", version="aiwei " + __version__)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_output()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_rules:
        render_rules(args.format, sys.stdout)
        return 0

    known = {rule.id for rule in RULES} | set(CATEGORIES)
    disable = {t for item in args.disable for t in re.split(r"[\s,，]+", item) if t}
    unknown = sorted(disable - known)
    if unknown:
        parser.error("未知的规则或类别：{}（用 --list-rules 查看全部）".format("，".join(unknown)))
    if args.fail_above is not None and not 0 <= args.fail_above <= 100:
        parser.error("--fail-above 需要 0 到 100 之间的整数")
    if not args.paths:
        parser.error("请指定要检查的文件或目录，或者用 - 从标准输入读取")

    reports: List[Report] = []
    failed_inputs = False
    for display, text, error in iter_inputs(args.paths):
        if error is not None:
            failed_inputs = True
            sys.stderr.write("aiwei: {}: {}\n".format(display, error))
            continue
        reports.append(check_text(text or "", display, disable))

    if args.format == "json":
        payload = {"aiwei": __version__, "files": [r.to_dict() for r in reports]}
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    elif args.format == "github":
        render_github(reports, sys.stdout)
    else:
        render_text(reports, sys.stdout)

    if failed_inputs:
        return 2
    if args.fail_above is not None and any(r.score > args.fail_above for r in reports):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
