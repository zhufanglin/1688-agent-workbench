"""以老图为骨架试生一张图（直接调 Seedream，不经过工作台的任务/审批链路）。

用途：在把生图接进系统之前，先确认"保结构、升质感"这条路走不走得通、
以及**模型对中国字文案的还原度**——后者决定整个"重做"方案怎么设计
（如果文字还原不可靠，就该只生成画面、文字另用模板合成）。

参数与 image_service._call_images 保持一致：同样的 model / size 口径 /
`watermark=False`（不加 AI 水印）。区别只在于不走任务与计费台账。

用法：
    python scripts/try_seedream_reference.py <参考图> <输出图> [--prompt 文件]
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_PROMPT = """这是一张 1688 平台的商品主图，请以它为骨架重新生成一张。

必须保持不变的部分：
1. 整体版式布局、分区结构、文字块的位置和层级关系；
2. 产品主体的形态、材质、颜色、拍摄角度与画面占比；
3. 原有中文文案的内容、字体气质与排布位置。

需要提升的部分：
1. 光影更讲究，产品更有立体感和高级质感；
2. 边缘更锐利清晰，细节（纹理、烫金、压纹）更明显；
3. 背景干净均匀，色调统一、更现代；
4. 整体达到精品电商主图的完成度。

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


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='以老图为骨架试生一张图')
    parser.add_argument('output', help='输出图路径')
    parser.add_argument('--input', dest='image',
                        help='参考图路径；不给则纯文生图（例如只生成背景）')
    parser.add_argument('--prompt-file', help='提示词文件；不给则用内置的"保结构升质感"提示词')
    parser.add_argument('--size', default='2048x2048', help='输出尺寸，主图默认 2048x2048')
    args = parser.parse_args()

    env = load_env(PROJECT_ROOT / 'backend' / '.env')
    api_key = env.get('ARK_API_KEY')
    if not api_key:
        print('backend/.env 里没有 ARK_API_KEY，无法生图')
        return 2

    prompt = (Path(args.prompt_file).read_text(encoding='utf-8')
              if args.prompt_file else DEFAULT_PROMPT)
    reference = None
    if args.image:
        reference = Path(args.image)
        if not reference.exists():
            print(f'参考图不存在：{reference}')
            return 2

    from openai import OpenAI  # 延迟导入，未装依赖时也能看到友好报错

    client = OpenAI(api_key=api_key,
                    base_url=env.get('ARK_BASE_URL', 'https://ark.cn-beijing.volces.com/api/v3'))
    model = env.get('IMAGE_MODEL', 'doubao-seedream-5-0-260128')

    extra_body: dict = {'watermark': False, 'sequential_image_generation': 'disabled'}
    if reference is not None:
        extra_body['image'] = [
            'data:image/jpeg;base64,' + base64.b64encode(reference.read_bytes()).decode()]
        print(f'参考图：{reference.name}（{round(reference.stat().st_size / 1024)} KB）')
    else:
        print('参考图：无（纯文生图）')
    print(f'模型：{model}　尺寸：{args.size}')

    response = client.images.generate(
        n=1,
        model=model,
        prompt=prompt,
        size=args.size,
        response_format='b64_json',
        extra_body=extra_body,
    )

    if not response.data or not response.data[0].b64_json:
        print('供应商没有返回图片字节')
        return 1
    payload = base64.b64decode(response.data[0].b64_json, validate=True)
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)

    usage = getattr(response, 'usage', None)
    print(f'已生成：{target}　{round(len(payload) / 1024)} KB')
    print(f'response id：{getattr(response, "id", None)}')
    if usage is not None:
        print('usage：' + json.dumps(
            usage.model_dump() if hasattr(usage, 'model_dump') else str(usage),
            ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
