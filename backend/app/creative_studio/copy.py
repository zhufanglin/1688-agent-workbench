"""从需求里识别**要逐字呈现的画面文字**（确定性，不调模型，不花钱）。

为什么要有这个模块 —— 2026-09-16 用户的判断：

「画面文案这个功能冗余了，此功能应该在用户写提示词时就能完成的」。

原设计里 `copy_mode` / `copy_text` 是**独立于需求的第二个真相来源**，于是会自相矛盾：
用户在需求里写了「写上限时 5 折」，面板却停在「不添加文案」，
最终提示词里同时出现
  「用户需求：…写上限时 5 折」和「文案规则：不添加任何叠加文案」——
**面板赢，而且用户看不见这场冲突**。

现在把它并回需求：**文案只有一个来源 = 用户写的需求**。
  * 需求里明确给了要呈现的文字 → `exact`，逐字呈现；
  * 没给 → `none`，不添加叠加文案（保留实物已有的印字与标志）。

判据要**保守**：认错的代价是把半句需求印到买家看的图上，比漏认严重得多。
所以只认两类明确的写法：
  1. **引号里的内容**（“…”「…」《…》'…'）—— 最可靠；
  2. **"写上/下面写/标题是…"后面紧跟的内容** —— 且该分句里不能有否定词
     （因为「别加别的字」里的"字"不是要加的文案）。

用户没写引号、也没写"写上"，只是说「杯身上印的 YUMMY 要看得清」时，
**不**识别为 `exact` —— YUMMY 是商品**已有的**印字，属于"保留实物印字"，
走 `none` 模式即可（该模式本就写明"保留实物本身已有的印字与标志"）。
把它当 `exact` 会让模型在图上**再加一遍**。
"""
from __future__ import annotations

import re

# 分句：否定词的作用范围只在本分句内，所以先切开再判。
_CLAUSE_SPLIT = re.compile(r'[，,。；;！!？?\n]')

# 否定/禁止的写法。出现在分句里 → 这个分句不是"要呈现的文字"。
_NEGATIVE = re.compile(r'不要|不用|别|勿|禁止|无需|不添加|不加|不叠加|不写|没有|不出现')

# 判据一：引号里的内容（中文引号与英文直引号都要认）
_QUOTED = re.compile(r'[“"「『《]([^”"」』》]{1,40})[”"」』》]|\'([^\']{1,40})\'')

# 判据二：动作词 + 紧跟的内容（没有引号时的口语写法）
_ACTION = re.compile(
    r'(?:写上|写下|写一句|写一行|写个|写成|加上|加个|加一行|添加|标注|打上|印上|'
    r'文字写|大字写|文案写|文案是|文字是|标题是|标语是|'
    r'(?:下面|底部|上面|上方|中间|左边|右边|左上角|右上角|左下角|右下角|画面上|画面中|画面下方)'
    r'(?:写|加|放|打)上?)\s*[：:，,]?\s*([^\s，,。；;！!？?、]{1,30})'
)

# 抓到的内容如果本身就是这些词，说明抓到的是"要求"而不是"文案"。
_STOPWORDS = {'字', '文字', '文案', '别的字', '别的文字', '东西', '一下', '一点点',
              '几个字', '几个词', '上字', '文字吗'}


def _clean(raw: str) -> str:
    return (raw or '').strip().strip('“”"\'‘’「」『』《》 ：:，,')


def derive_copy(brief: str) -> dict:
    """从需求里取出要逐字呈现的文案。

    返回 `{'copy_mode': 'exact'|'none', 'copy_text': str, 'evidence': [分句…]}`。
    `evidence` 是"这句话凭什么被当成文案"，好让界面把它摊开给用户看 ——
    自动识别最怕变成黑箱。
    """
    text = (brief or '').strip()
    found: list[str] = []
    evidence: list[str] = []
    for clause in _CLAUSE_SPLIT.split(text):
        clause = clause.strip()
        if not clause or _NEGATIVE.search(clause):
            continue
        for match in _QUOTED.finditer(clause):
            candidate = _clean(match.group(1) or match.group(2) or '')
            if candidate and candidate not in _STOPWORDS and candidate not in found:
                found.append(candidate)
                evidence.append(clause)
        for match in _ACTION.finditer(clause):
            candidate = _clean(match.group(1))
            if not candidate or candidate in _STOPWORDS or candidate in found:
                continue
            found.append(candidate)
            evidence.append(clause)
    if not found:
        return {'copy_mode': 'none', 'copy_text': '', 'evidence': []}
    return {'copy_mode': 'exact', 'copy_text': '\n'.join(found),
            'evidence': list(dict.fromkeys(evidence))}


def explain(brief: str) -> dict:
    """给界面看的只读说明：这次会怎么处理画面文字，凭据是什么。"""
    derived = derive_copy(brief)
    if derived['copy_mode'] == 'exact':
        lines = derived['copy_text'].split('\n')
        note = '将从需求里逐字呈现：' + '、'.join(f'「{line}」' for line in lines)
    else:
        note = ('需求里没写要加到画面上的文字，本次不添加叠加文案'
                '（商品自己已有的印字与标志会保留）。')
    return {**derived, 'note': note}
