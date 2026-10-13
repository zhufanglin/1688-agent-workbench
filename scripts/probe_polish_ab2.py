"""润色 A/B：**同一句需求，不给图 vs 给图** —— 看它是否真的"贴合用户写的提示词"。

背景（用户 2026-09-16 反馈）：
  1. 「让它看参考图」—— 此前 `polish(brief)` 只拿得到文字，看不见商品；
  2. 「润色只是把原话换个说法还回来」—— 上一轮把"不许新增"写死后，模型选了最安全的路。

判据（三条同时看，缺一条都不算过）：
  * 相似度 < 1.0       —— 它在干活，不是原话复制；
  * unrequested 为空    —— 它没加用户没说、也没有图上依据的东西；
  * 有图时写出图上可见的事实 —— 这才是"贴合"。

只跑真实模型，不打桩。费用：两次文字/视觉调用。
"""
from __future__ import annotations

import difflib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from app.config import Settings                                    # noqa: E402
from app.creative_studio.config import Settings as StudioSettings  # noqa: E402
from app.creative_studio.phrasing import summarise, unrequested_visual_clauses  # noqa: E402
from app.creative_studio.providers import Providers                # noqa: E402

BRIEF = '给这个保温杯做一张主图，杯身上印的 YUMMY 要看得清，别加别的字'
# 第二组才是"看图有没有用"的真实场景：需求**没说是什么商品**，只看文字根本写不出画面。
VAGUE_BRIEF = '给我这个商品做一张主图，白底，拍得干净点'
# 一张真实存在的参考图（原创作台示例素材），只用于验证链路，不外传
IMAGE = ROOT / 'studio-frontend' / 'public' / 'examples' / 'pig-cloud.png'


def ratio(source: str, result: str) -> float:
    return round(difflib.SequenceMatcher(None, source, result).ratio(), 3)


def run(settings, label: str, brief: str, refs: list[Path]) -> None:
    provider = Providers(settings)
    print(f'【{label}】用户写的: {brief}（{len(brief)} 字）'
          f'{"｜附带 1 张参考图" if refs else "｜没有图"}')
    try:
        text = provider.polish(brief, refs)
    except Exception as error:                         # noqa: BLE001 — 探针要看真实报错
        print(f'  调用失败：{type(error).__name__}: {str(error)[:160]}\n')
        return
    unrequested = getattr(provider, 'last_unrequested', None) or []
    # 结果里"文字需求没说、只能来自图"的内容 —— 这才是看图的价值所在
    from_image = [w for w in ('小猪', '云朵', '云', '粉色', '猪', '参考图') if w in text]
    print(f'  {text}')
    print(f'  长度 {len(text)} 字｜相似度 {ratio(brief, text)}')
    print(f'  用户没写却出现: {summarise(unrequested) or "（无）"}')
    print(f'  可能来自图的事实: {"、".join(from_image) or "（无）"}\n')


def main() -> None:
    settings = StudioSettings.from_workbench(Settings(_env_file=str(ROOT / 'backend' / '.env')))
    if not settings.vision_key:
        print('文字模型未配置，跳过。')
        return
    refs = [IMAGE] if IMAGE.exists() else []
    print(f'参考图: {IMAGE.name} 存在={IMAGE.exists()}（图里是：云朵上的小猪）\n')

    # 第一组：需求已说清商品 → 主要是"别加戏、别空转"
    run(settings, 'A1 不给图', BRIEF, [])
    run(settings, 'A2 给图', BRIEF, refs)
    # 第二组：需求没说商品 → 看过图才可能写对
    run(settings, 'B1 不给图', VAGUE_BRIEF, [])
    run(settings, 'B2 给图', VAGUE_BRIEF, refs)


if __name__ == '__main__':
    main()
