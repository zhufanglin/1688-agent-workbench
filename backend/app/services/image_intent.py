"""Read intent takes precedence over creation keywords in image conversations."""
import re


def is_image_query(text):
    return bool(re.search(r'图|海报|素材', text) and re.search(
        r'看看|查看|查询|查一下|找一下|列出|历史|记录|做了什么|生成了什么|在哪|好了没|完成了没|进度', text))
