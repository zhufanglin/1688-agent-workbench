"""Local, non-billable checks. Never rewrite the user's copy.

2026-09-16 调整（画面文案功能并入需求）：

原先这里有一条「需求要求不添加文字，但已填写指定文案」的冲突检查 —— 它拦的是
**两个真相来源打架**：需求写"不添加文字"，面板却填了 copy_text。
现在文案由 `copy.derive_copy(brief)` **从需求推导**，两个来源合一，
那种冲突在结构上已经不可能出现，所以那条检查删掉了。

留下的这条仍然有用：推导出来的文案是**从需求里摘的**，如果用户写的是
「下面写"不要改变商品"」这种，摘出来的东西其实是制作指令，会被当成印在图上文字。
"""
import re

_INSTRUCTION_LIKE = re.compile(
    r'采用.{0,12}(?:光拍摄|光线拍摄)|严格保留商品|保持商品.{0,8}(?:结构|五官|色彩)|'
    r'不要改变商品|(?:背景|构图|镜头|光线)要求[:：]')


def check_conflicts(data):
    brief = data.get('brief', '')
    problems = []
    # 从需求推导出来的文案（不再读 data 里的 copy_text：那个字段已从契约移除）
    from .copy import derive_copy
    derived = derive_copy(brief)
    copy = derived['copy_text'].strip()
    if derived['copy_mode'] == 'exact' and copy:
        for index, line in enumerate(copy.splitlines(), 1):
            if _INSTRUCTION_LIKE.search(line):
                problems.append(
                    f'从需求里识别出的画面文字第{index}行疑似制作指令：「{line[:100]}」。'
                    '这些内容会被当作印在图片上的文字。建议把它移到需求里用引号之外的方式表达，'
                    '或确认确实要印这句。')
    if problems:
        raise ValueError('生成前检查发现冲突，尚未调用模型：\n' + '\n'.join(problems)
                         + '\n请修改后重新准备并确认；系统未改动你的原文。')
