"""Versioned text-rendering contract for native ecommerce long images."""

MARKER = '[DETAIL_TEXT_POLICY_V3]'
CONTRACT = '''
[DETAIL_TEXT_POLICY_V3]
中文文字准确性优先于装饰复杂度。先在内部整理本次要求的逐字文案清单，再安排文字区域，最后绘制；不要在图片里输出清单或检查过程。
指定文案是唯一排版文字来源，不同义改写，不从参考海报抄写额外卖点、参数、承诺。标点、数字、单位和品牌逐字保留。
标题同样必须逐字准确，不能豁免检查。品牌和品名使用规范简体字；优先清晰粗宋体或楷体，不使用草书、连笔或导致形近字混淆的装饰笔画。参考图中的错误字形不是需要保留的设计。若指定毛笔风格，只保留墨色和笔触质感，笔画结构必须与规范字一致；准确性与书法效果冲突时选择准确性。
正文、场景标签、参数使用清晰常规中文黑体或宋体，完整字形；不连笔、不艺术变形、不挤压拉伸。提高文字与背景对比，正文下方保持低纹理留白；文字密度过高时扩大区域而非缩小字。
商品照片决定品牌、瓶型和包装；成品参考图只决定布局、色彩、光影。包装可读文字依据实拍逐字保持，不把包装重绘成近似文字。无法辨认的小字不得编造，不放大成伪汉字；保持真实摄影尺度与自然细节。
修复已有长图时，只修改指定错误文字及其紧邻背景，保持原有版式、图片、颜色、其余正确文字。不要为了纠错重新设计全页。
输出前在内部逐区核对：大标题、品牌和品名、正文、场景标签、参数；重点检查形近字、漏字、多字、乱码和单位。发现不一致先修正再输出。只输出一个完整长图，不输出多个独立图片。
此要求是模型自检指令，不表示外部OCR验收已通过。
'''.strip()


def apply_detail_text_policy(prompt: str, size: str) -> str:
    if MARKER in prompt:
        return prompt
    try:
        width, height = map(int, size.split('x'))
    except (ValueError, AttributeError):
        return prompt
    if width <= 0 or height < width * 2 or not any(word in prompt for word in ('电商', '详情', '长图')):
        return prompt
    return prompt + '\n\n' + CONTRACT
