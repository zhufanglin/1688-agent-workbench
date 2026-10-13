"""用另一条生图通道（gpt-image-2.5）试重绘，检验"换个模型能不能保住盒面文字"。

背景：Seedream 5.0 整图重绘时盒面印刷会糊成乱码。判断是原理问题
（生成模型不排字，只画像字的形状），与模型档次无关。这里换一条通道实测验证。

用的是工作台里另一条已配置的通道：
  backend/.env 的 ECOMMERCE_IMAGE_KEY / ECOMMERCE_IMAGE_BASE_URL / ECOMMERCE_IMAGE_MODEL

用法：
    python scripts/try_gpt_image.py --input 原图 --output 输出 [--mode edit|generate]
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_PROMPT = """这是一张 1688 平台的商品主图。请以它为骨架重新生成一张。

必须保持不变：整体版式布局、分区结构、文字块的位置和层级；产品主体的形态、材质、
颜色、拍摄角度与画面占比；原有中文文案的内容、字体气质与排布位置，
尤其是包装盒盒面上印刷的品牌名、参数、图标内数字和侧面小字，一个字都不能变、
不能重新绘制、不能改写字形，必须和原图完全一致。

需要提升：光影更讲究、产品更有立体感和高级质感；边缘更锐利，
印刷的纹理细节更明显；背景干净均匀、色调统一更现代。

输出正方形 1:1。不要添加任何水印、logo、二维码，也不要添加原有文案之外的新文字。"""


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


def save_response(response, target: Path) -> None:
    item = response.data[0]
    payload = None
    if getattr(item, 'b64_json', None):
        payload = base64.b64decode(item.b64_json, validate=True)
    elif getattr(item, 'url', None):
        import urllib.request
        with urllib.request.urlopen(item.url, timeout=120) as handle:
            payload = handle.read()
    if not payload:
        raise SystemExit('供应商没有返回图片数据')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='用 gpt-image 通道试重绘')
    parser.add_argument('--input', required=True, help='参考图')
    parser.add_argument('--output', required=True, help='输出图')
    parser.add_argument('--mode', choices=('edit', 'generate'), default='edit',
                        help='edit=带参考图重绘（走 images.edit）；generate=纯文生图')
    parser.add_argument('--prompt-file', help='提示词文件；不给则用内置提示词')
    parser.add_argument('--size', default='1024x1024')
    args = parser.parse_args()

    env = load_env(PROJECT_ROOT / 'backend' / '.env')
    api_key = env.get('ECOMMERCE_IMAGE_KEY')
    if not api_key:
        print('backend/.env 里没有 ECOMMERCE_IMAGE_KEY')
        return 2

    source = Path(args.input)
    if not source.exists():
        print(f'参考图不存在：{source}')
        return 2
    prompt = (Path(args.prompt_file).read_text(encoding='utf-8')
              if args.prompt_file else DEFAULT_PROMPT)

    from openai import OpenAI

    client = OpenAI(api_key=api_key,
                    base_url=env.get('ECOMMERCE_IMAGE_BASE_URL'),
                    max_retries=0, timeout=300)
    model = env.get('ECOMMERCE_IMAGE_MODEL', 'gpt-image-2.5')
    print(f'通道：{env.get("ECOMMERCE_IMAGE_BASE_URL")}')
    print(f'模型：{model}　模式：{args.mode}　尺寸：{args.size}')
    print(f'参考图：{source.name}（{round(source.stat().st_size / 1024)} KB）')

    try:
        if args.mode == 'edit':
            with source.open('rb') as handle:
                response = client.images.edit(
                    model=model, image=handle, prompt=prompt, size=args.size, n=1)
        else:
            response = client.images.generate(
                model=model, prompt=prompt, size=args.size, n=1)
    except Exception as error:  # noqa: BLE001 - 代理通道的错误形状未知
        print(f'调用失败：{type(error).__name__}: {str(error)[:400]}')
        return 1

    target = Path(args.output)
    save_response(response, target)
    print(f'已生成：{target}　{round(target.stat().st_size / 1024)} KB')
    usage = getattr(response, 'usage', None)
    if usage is not None:
        print('usage：' + json.dumps(
            usage.model_dump() if hasattr(usage, 'model_dump') else str(usage),
            ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
