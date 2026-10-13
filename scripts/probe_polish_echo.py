"""润色到底有没有在干活：把"重复原话"和"加了没说的事"分别量出来。

判据两条，缺一不可：
  ① 不能跟原文**逐字一样**（那等于没润色，用户白点一下）；
  ② 不能出现原文没有的**画面词**（那是我上一轮修掉的毛病）。
用相似度 + 长度比 + unrequested 三条一起看。
"""

from __future__ import annotations

import difflib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from app.config import Settings  # noqa: E402
from app.creative_studio.config import Settings as StudioSettings  # noqa: E402
from app.creative_studio.phrasing import polish_instruction, summarise, unrequested_visual_clauses  # noqa: E402
from app.creative_studio.providers import Providers  # noqa: E402

BRIEFS = [
    '给这个保温杯做一张主图，杯身上印的 YUMMY 要看得清，别加别的字',
    '保温杯，白底，拍得干净点，我要放店铺首页，竖着的',            # 口语、零散、有隐含诉求
    '做个杯子的图 好看点 要有质感 下面写 限时特惠',                  # 更乱：语气词、无标点
]


def main() -> None:
    env_file = ROOT / 'backend' / '.env'
    settings = StudioSettings.from_workbench(
        Settings(_env_file=str(env_file) if env_file.exists() else None))
    if not settings.vision_key:
        raise SystemExit('本地没有文字模型密钥，跳过')

    provider = Providers(settings)
    for brief in BRIEFS:
        text = provider.json_call(polish_instruction(brief), [])[0].get('prompt', '').strip()
        ratio = difflib.SequenceMatcher(None, brief, text).ratio()
        added = unrequested_visual_clauses(brief, text)
        print('-' * 70)
        print('原文  :', brief, f'（{len(brief)} 字）')
        print('润色后:', text, f'（{len(text)} 字）')
        print(f'相似度: {ratio:.2f}   长度比: {len(text)/max(len(brief),1):.2f}')
        print('逐字相同（等于没润色）:', brief.strip() == text)
        print('加了原文没有的画面词:', summarise(added) if added else '（无）')


if __name__ == '__main__':
    main()
