"""让视觉模型读图并回答问题（可一次传多张做对比）。

存在的理由很实际：跑自动化的这个模型不一定能看图，但"生成的图对不对"必须有人看。
把它做成一个可复用的工具，审图、核对文案、判断排版是否走样都走这条路。

用法：
    python scripts/vision_compare.py --ask "问题" 图1 [图2 ...]
"""

from __future__ import annotations

import argparse
import base64
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

MIME = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
        '.webp': 'image/webp', '.bmp': 'image/bmp'}


def load_env(path: Path) -> dict:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, value = line.partition('=')
        env[key.strip()] = value.strip().strip("'\"")
    return env


def data_uri(path: Path) -> str:
    mime = MIME.get(path.suffix.lower(), 'image/jpeg')
    return f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode()


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='用视觉模型读图')
    parser.add_argument('images', nargs='+', help='图片路径，按顺序传给模型')
    parser.add_argument('--ask', required=True, help='要问的问题')
    parser.add_argument('--model', help='覆盖模型名（默认用 ARK_MODEL_DEEP）')
    parser.add_argument('--max-tokens', type=int, default=1600)
    args = parser.parse_args()

    env = load_env(PROJECT_ROOT / 'backend' / '.env')
    api_key = env.get('ARK_API_KEY')
    if not api_key:
        print('backend/.env 里没有 ARK_API_KEY')
        return 2

    paths = [Path(item) for item in args.images]
    for path in paths:
        if not path.exists():
            print(f'图片不存在：{path}')
            return 2

    from openai import OpenAI

    client = OpenAI(api_key=api_key,
                    base_url=env.get('ARK_BASE_URL', 'https://ark.cn-beijing.volces.com/api/v3'))
    model = args.model or env.get('ARK_MODEL_DEEP') or env.get('ARK_MODEL_BALANCED')

    content: list[dict] = [{'type': 'text', 'text': args.ask}]
    for path in paths:
        content.append({'type': 'image_url', 'image_url': {'url': data_uri(path)}})

    print(f'模型：{model}　图片：{[p.name for p in paths]}')
    response = client.chat.completions.create(
        model=model,
        messages=[{'role': 'user', 'content': content}],
        temperature=0.2,
        max_tokens=args.max_tokens,
    )
    print()
    print(response.choices[0].message.content)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
