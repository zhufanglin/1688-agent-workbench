"""平台类目属性的模板与取值校验。

1688 的类目属性**不是自由文本**：绝大多数取值必须是平台给的那几个选项之一。
而这些选项只存在于**真实的发布页**上 —— 所以模板是"从页面上抄下来的标准答案"，
不是猜的（`category_templates/paper-box.json` 就是从纸盒类目的发布页读出来的：
每条属性带平台编号、名称、是否必填、控件类型、能否自由输入、以及可选值列表）。

两件事在这里做掉，都不碰浏览器：

  * **按类目找模板**：执行器拿页面上读到的类目路径来匹配；
  * **把"属性名 → 值"翻译成可写条目**：名字翻译成平台编号（编号比名字稳，
    平台随时会改中文名），同时把不合法的地方挑出来报给调用方 ——
    比如"烫金"根本不在"工艺"的选项里。这件事必须在**写之前**做，
    否则就是往页面上灌一个平台不认的值，白写一趟还看不出问题。

选项列表没抄全的属性，这里**如实报告"可选值未知"**，而不是假装校验过了。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent / "category_templates"


class CategoryTemplateError(RuntimeError):
    pass


def normalise(text: object) -> str:
    """归一化用于比较的文本。

    页面上属性名带必填星号、中文之间还常常插了空格（实测「取 消确 认」这种），
    所以比较前统一去掉空白和开头的星号。
    """
    return re.sub(r"\s+", "", str(text or "")).lstrip("*")


def load_templates() -> list[dict]:
    if not TEMPLATE_DIR.is_dir():
        return []
    templates = []
    for path in sorted(TEMPLATE_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CategoryTemplateError(f"{path.name} 不是合法模板：{error}") from error
        data["_file"] = path.name
        templates.append(data)
    return templates


def find_template(category_name: str | None) -> dict | None:
    """按页面上的类目路径找模板。

    匹配用**末级类目名**：页面上读到的路径写法不统一
    （`包装 > 纸类包装容器 > 纸盒` 和 `玩具公仔、玩偶、娃娃玩偶` 是两种风格），
    按整串匹配会一直匹配不上，而末级名是两种写法里都在的。
    """
    leaf = normalise((category_name or "").split(">")[-1])
    if not leaf:
        # 也可能是「玩具公仔、玩偶、娃娃玩偶」这种没有分隔符的写法，取最后一段
        leaf = normalise(category_name)
    for template in load_templates():
        segments = [normalise(part) for part in (template.get("category_path") or [])]
        if not segments:
            continue
        if segments[-1] and segments[-1] in leaf:
            return template
    return None


def template_summary(template: dict) -> dict:
    """给回执用的模板摘要 —— 只说"用了哪份模板"，不把整份 20 条属性塞进去。"""
    return {
        "file": template.get("_file"),
        "category_path": template.get("category_path"),
        "attribute_count": len(template.get("attributes") or []),
    }


def resolve_values(template: dict, wanted: dict[str, str]) -> tuple[list[dict], list[str]]:
    """把「属性名 → 值」翻译成可写条目，并把问题挑出来。

    返回 `(条目列表, 问题列表)`。条目形如
    `{'id': '894', 'name': '工艺', 'value': '烫金', ...}`，驱动只认 `id` 和 `value`。

    问题分两种，都会原样报给调用方：
      * 模板里没这个属性名（名字写错了，或者这个类目根本没这一项）；
      * 值不在平台给的选项里 —— 这种**必须拦住**。平台对面那个属性是买家筛选用的，
        填一个不在选项里的值，页面可能收下，但买家按属性筛的时候搜不到你，
        等于花钱买了个搜不到的属性 —— 比"少填一条"更糟。
    """
    index: dict[str, dict] = {}
    for attribute in (template.get("attributes") or []):
        index[normalise(attribute.get("name"))] = attribute

    items: list[dict] = []
    problems: list[str] = []
    for raw_name, raw_value in (wanted or {}).items():
        name = normalise(raw_name)
        value = str(raw_value or "").strip()
        attribute = index.get(name)
        if not value:
            problems.append(f"「{raw_name}」的值为空，未写入")
            continue
        if attribute is None:
            # 模板里没有这一项 —— **不能因此拒掉它**。
            # 属性集**按表单不同**（实测 2026-09-15：类目模板 20 项来自"新建商品"那张表单，
            # 而打开草稿的那张页面上是另外 7 项：是否进口/加工定制/用途/纸盒类型/品牌/误差/内径）。
            # 写入是按**页面上的名字**当场解析编号的，所以这里照收；
            # 这一项"平台认不认"的判断交给页面（写入时当场核对）——
            # 在这里拒绝，等于拿另一张表单的清单否掉用户在这张表单上看到的东西。
            items.append({
                "id": None,
                "name": raw_name,
                "value": value,
                # 模板里没有 → 选项当然未知，也判不了可不可输入。
                # `free_input` 记 False（而不是 True）是为了让上层那条
                # "可选值模板里还没抄全，只能以页面读回为准"的提示**真的响**：
                # 这一项我们确实什么都没校验过，不能装作校验过了。
                "options_known": False,
                "free_input": False,
                "not_in_template": True,
            })
            continue

        options = [str(option) for option in (attribute.get("options") or [])]
        free_input = bool(attribute.get("free_input"))
        if options:
            allowed = {normalise(option) for option in options}
            if normalise(value) not in allowed:
                preview = "、".join(options[:8])
                # 平台允许自由输入的属性（组合框）也一并拦住：页面上确实打得进去，
                # 但那个值不属于平台的筛选值，买家按属性筛的时候搜不到，
                # 等于花钱买了个搜不到的属性 —— 这比"少填一条"更糟。
                hint = "；该属性允许自由输入，但自动填只认平台给出的选项" if free_input else ""
                problems.append(
                    f"「{attribute.get('name')}」不接受 {value!r}，可选值：{preview}"
                    f"{'…' if len(options) > 8 else ''}{hint}"
                )
                continue
        items.append({
            "id": str(attribute.get("id")),
            "name": attribute.get("name"),
            "value": value,
            # 两个事实分开报，别混成一个：
            #   options_known —— 模板里抄到了这个属性的可选值；
            #   free_input    —— 平台允许直接打字（组合框）。
            # 两者都为假时，"平台认不认这个值"就**没法在校验阶段判断**，
            # 只能靠写入后的读回。这种属性要在回执里点出来，不能装作校验过了。
            "options_known": bool(options),
            "free_input": free_input,
        })
    return items, problems
