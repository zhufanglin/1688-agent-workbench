"""Conservative checks for unsupported action claims in model-authored prose.

These checks are defense in depth, not a replacement for persisted execution state.
"""
import re

_ACTION = r"(?:发送|发给|发出|发过去|联系|转交|转发|交给|安排|通知|发布|上架|下单|付款|支付|提交|上传|生图|出图|(?:生成|制作|完成).{0,12}(?:图片|主图|详情图|视频)|设计师.{0,8}(?:收到|接单|处理))"
_DONE = r"(?:已|已经|成功|完成|帮你|替你|为你)"
_ENGLISH = re.compile(r"\b(?:I(?:'ve| have)?|we(?:'ve| have)?)\s+(?:(?:already|successfully|have)\s+)*(?:sent|generated|published|uploaded|contacted|paid|submitted|forwarded)\b", re.I)


def unsupported_execution_claim(text: str, *, allow_text_result: bool = False) -> bool:
    for sentence in re.split(r'[。！？\n]', text):
        if re.search(_DONE + r'.{0,32}' + _ACTION, sentence) or re.search(_ACTION + r'.{0,24}(?:好了|完成了|成功了|了\s*$)', sentence):
            return True
        if _ENGLISH.search(sentence):
            return True
        if re.search(r'(?:图片|主图|详情图|视频).{0,12}(?:已|已经|成功).{0,12}(?:生成|完成|做好|制作)', sentence):
            return True
        if not allow_text_result and re.search(r'(?:已|已经|完成了).{0,16}(?:整理|保存|完成|记住|记下|做好)', sentence):
            return True
    return False


def grounded_chat(text: str) -> str:
    if unsupported_execution_claim(text):
        return '这条消息没有对应的业务执行结果，不能据此确认已经完成。请说明要处理的商品和具体操作，我会在任务中展示进度；需要审批时会暂停。'
    return text
