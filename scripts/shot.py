"""给指定页面截图。

审页面状态时用：**截图给人看，DOM 数据给判断**。很多弹层和布局问题
在源码里看不出来，只在画面里出现；反过来，尺寸和数量这类判断又不能靠看图。
两条一起用才快。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='页面截图')
    parser.add_argument('--match', default='publish.htm', help='页面 URL 关键字')
    parser.add_argument('--output', required=True, help='输出 png 路径')
    parser.add_argument('--probe', default='!!document.title', help='页面就绪探针')
    args = parser.parse_args()

    target, session = cdp.pick_healthy_page(PORT, args.match, args.probe)
    # 后台标签页截图可能是陈旧合成帧（两次截图字节完全相同就是中招了）
    session.send('Page.bringToFront', timeout=10)
    time.sleep(0.8)
    data = session.screenshot(timeout=30)

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f'已截图：{out}　{round(len(data) / 1024)} KB')
    print(f'地址：{session.evaluate("location.href")}')
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
