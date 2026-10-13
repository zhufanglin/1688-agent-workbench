"""Input contract for the controlled 1688 browser worker.

Nothing here is inferred. Every platform field the worker is allowed to write
must be present in `mapping`; absent fields are reported as skipped instead of
being filled with a guess. Prices follow the same rule as the offline module:
a two-decimal string, never a float.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

StepName = Literal[
    "create_draft",
    "read_page",
    "title",
    "main_image",
    "detail_image",
    "category_attributes",
    "single_sku",
    "delivery_time",
    "dimensions",
    "compare",
    "save_draft",
    "publish",
]

# 默认步骤里**没有** publish，也**没有** create_draft。这两条都是刻意的：
#   * 发布是不可逆的，不能靠"忘了取消勾选"就发生，必须是调用方显式提出；
#   * 新建草稿会在店铺里多出一条草稿，同样不该是默认行为 —— 写已有草稿时
#     我们要的恰恰是"绝不带 operator=new"，两种意图不能混在一个默认值里。
DEFAULT_STEPS: tuple[StepName, ...] = (
    "read_page",
    "title",
    "main_image",
    "detail_image",
    "category_attributes",
    "single_sku",
    "dimensions",
    "compare",
    "save_draft",
)

STEP_LABELS: dict[str, str] = {
    "create_draft": "新建草稿",
    "read_page": "读取发布页",
    "title": "填写标题并读回",
    "main_image": "上传主图",
    "detail_image": "上传详情图",
    "category_attributes": "核对类目属性",
    "single_sku": "填写单个SKU",
    "delivery_time": "填写发货时间",
    "dimensions": "填写件重尺",
    "compare": "逐项比对",
    "save_draft": "保存草稿",
    "publish": "发布商品",
}

PRICE_PATTERN = re.compile(r"^\d{1,9}\.\d{2}$")

# 「买家保障发货时间」的可选值 —— 2026-09-15 在纸盒现货表单（industry/publish.htm）
# 上实测读出。它是**发布前的硬门槛**（平台原文"第1行的发货时间为必填项"），
# 所以值必须在平台给的这些选项里，不能自由输入。
#
# 为什么这串写死在契约层：它是校验用的白名单，得在"请求进来的那一刻"就拦住
# （人填了个平台不认的值，与其等到写页面时才发现，不如当场拒掉）。
# 驱动在写之前**还会再读一次页面自己的选项**做二次核对 —— 白名单可能会过期，
# 页面不会。
DELIVERY_TIME_OPTIONS: tuple[str, ...] = (
    "当日发", "24小时发货", "48小时发货", "72小时发货",
    "4天发货", "5天发货", "6天发货", "7天发货", "10天发货", "15天发货", "20天发货",
)


class PriceTier(BaseModel):
    """价格阶梯的一档：买够 `quantity` 件，单价是 `price`。

    为什么要有这个模型，而不是只用 `price` + `stock`：1688 的工业品类目表单
    （纸包装就属于这里）**没有「可售数量」那一栏**，它的价格是一张
    「购买数量 → 单价」的阶梯表 —— 而这正好是"1000 件起、量大价优"该表达的地方。
    把它当两个散字段塞进去，就会出现"填了起订量、平台却没收到"这种看不出来的错。
    """

    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=9_999_999)
    price: str = Field(max_length=12)

    @field_validator("price")
    @classmethod
    def tier_price_is_two_decimals(cls, value: str) -> str:
        value = value.strip()
        if not PRICE_PATTERN.match(value):
            raise ValueError("阶梯价必须是两位小数的字符串，例如 2.80")
        return value


class FieldMapping(BaseModel):
    """Explicitly confirmed values. Anything missing is left untouched."""

    model_config = ConfigDict(extra="forbid")

    color_spec: str | None = Field(default=None, max_length=40)
    height_spec: str | None = Field(default=None, max_length=40)
    price: str | None = Field(default=None, max_length=12)
    stock: int | None = Field(default=None, ge=0, le=9_999_999)
    # 价格阶梯（可选）。给了它就**优先于** price/stock：阶梯是更准确的表达 ——
    # 数量和价格是绑在一起的，"1000 件 2.80 / 5000 件 2.20" 塞不进两个标量里。
    price_tiers: list[PriceTier] | None = Field(default=None, max_length=10)
    # 买家保障发货时间。**必须由人给**：这是商家对买家的承诺，不是能从素材推导的事实 ——
    # 执行器替商家许一个交期，比留空更危险。所以这里只做"值合法"的校验，
    # 绝不提供默认值。
    delivery_time: str | None = Field(default=None, max_length=20)
    length_cm: int | None = Field(default=None, ge=1, le=3000)
    width_cm: int | None = Field(default=None, ge=1, le=3000)
    height_cm: int | None = Field(default=None, ge=1, le=3000)
    weight_g: int | None = Field(default=None, ge=1, le=1_000_000)

    @field_validator("price")
    @classmethod
    def price_is_two_decimals(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not PRICE_PATTERN.match(value):
            raise ValueError("价格必须是两位小数的字符串，例如 19.90")
        return value

    @field_validator("price_tiers")
    @classmethod
    def tiers_are_a_usable_ladder(cls, value: list[PriceTier] | None
                                  ) -> list[PriceTier] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("价格阶梯不能是空列表（要么不给，要么至少一档）")
        quantities = [tier.quantity for tier in value]
        if len(set(quantities)) != len(quantities):
            raise ValueError("价格阶梯里有重复的购买数量，同一档位不能出现两次")
        if quantities != sorted(quantities):
            # 平台按顺序展示，乱序的阶梯在买家那边读起来是错的。
            raise ValueError("价格阶梯必须按购买数量递增排列")
        return value

    @field_validator("color_spec", "height_spec")
    @classmethod
    def spec_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("规格值不能为空白")
        return value

    @field_validator("delivery_time")
    @classmethod
    def delivery_time_must_be_a_platform_option(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("发货时间要么不给，要么给一个平台可选值（空白不是有效值）")
        if value not in DELIVERY_TIME_OPTIONS:
            preview = " / ".join(DELIVERY_TIME_OPTIONS)
            raise ValueError(f"发货时间必须是平台给出的可选值之一：{preview}")
        return value

    def dimensions(self) -> dict[str, int]:
        pairs = {
            "length_cm": self.length_cm,
            "width_cm": self.width_cm,
            "height_cm": self.height_cm,
            "weight_g": self.weight_g,
        }
        return {key: value for key, value in pairs.items() if value is not None}


class BrowserRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=100)
    task_id: str | None = Field(default=None, max_length=200)
    draft_id: str | None = Field(default=None, max_length=100)
    # 新建草稿：这次运行要**从零建一个商品草稿**，而不是写一个已存在的草稿。
    #
    # 为什么要这个开关，而不是"草稿号为空就自动新建"：因为这两件事的安全含义正好相反。
    # 写已有草稿时，`operator=new` 是个**危险的污染**（它让 1688 渲染"新建商品"的
    # 空白表单，哪怕地址里带着 draftId，主图槽全是空的，光看地址栏发现不了）；
    # 而新建草稿时，走的**必须是** 1688 自己的「新建商品」页。所以用显式开关把两种
    # 运行模式分开，绝不靠"猜意图"。开了这个开关，draft_id 必须留空 ——
    # 草稿号是保存那一刻平台才分配的，事先给一个反而是错的。
    create_draft: bool = False
    # 新建草稿要选的平台类目（`包装 > 纸类包装容器 > 纸盒`）。只有末级类目名会
    # 真的被点到，整串留着是为了让人能一眼核对，也是页面类目核对时的期望值。
    platform_category: str | None = Field(default=None, max_length=120)
    # 新建草稿的商品类型。这不是可有可无的元数据 —— 它决定平台渲染哪一套发布表单
    # （现货 → `popular/publish.htm`，加工定制 → `processing/publish.htm`），
    # 两套表单的必填项都不一样。所以**不给默认值**，必须由调用方明确指定。
    product_type: Literal["现货", "加工定制"] | None = None
    title: str | None = Field(default=None, max_length=60)
    # 显式指定主图（按顺序，最多 5 张 —— 平台就 5 个主图槽）。
    # 留空则用资料快照里 role=main 的那一张（老的资料驱动路径）。
    # 之所以要能在请求里指定：文件夹摄入那条链路**没有资料快照**，
    # 图是直接从用户丢进来的文件夹里读的。
    main_image_paths: list[str] | None = Field(default=None, max_length=5)
    mapping: FieldMapping = Field(default_factory=FieldMapping)
    steps: list[StepName] | None = None
    save_draft: bool = False
    # 草稿首张主图已有图时的行为。keep（默认）= 记 skipped，不覆盖，避免误删人工挑好的图；
    # replace = 先删除现有首图再上传资料主图。这是**破坏性动作**，必须由调用方显式要求，
    # 并且会进入内容指纹与人工确认单摘要。
    main_image_mode: Literal["keep", "replace"] = "keep"
    # 详情页图片。keep（默认）= 详情区还没有图时才插入，已经有图就记 skipped ——
    # 这条默认值不是随手定的：详情内容就是若干 `<img>` 拼成的 HTML，重跑一次 append
    # 就会把整组图叠第二遍，而"已经插过"这件事在平台上抹不回去。
    # append = 无论有没有都追加到现有内容之后。
    detail_image_mode: Literal["keep", "append"] = "keep"
    # 显式指定要上传的详情图（按顺序，最多 40 张 —— picman 弹层单次上限就是 40，
    # 超过会自动分批）。留空则用资料快照里 role=detail 的素材。
    detail_image_paths: list[str] | None = Field(default=None, max_length=200)
    # 类目属性：{"工艺": "烫金", "层数": "三层"}。键用**平台页面上的属性名**
    # （写给人看的那种），执行器按类目模板把它翻译成平台编号，并在写之前校验取值
    # 是否在平台给的选项里。留空 = 照旧报"需人工确认"，不做任何猜测。
    category_attributes: dict[str, str] | None = None
    acknowledge_no_publish: bool = False
    # 发布开关。默认关：**发布是不可逆的**，写错草稿改一下就行，发布写错了是在客户面前丢人，
    # 而且牵扯类目审核与资质，不是点几下能撤回来的。所以它必须由调用方显式打开，
    # 而且还要再单独确认一次（见 acknowledge_publish），并且进内容指纹 ——
    # 审批时是"只存草稿"、执行时改成"要发布"，指纹不同就会被拒。
    publish: bool = False
    acknowledge_publish: bool = False
    # 执行必须携带一张已通过的人工确认单；申请执行时留空。
    confirmation_id: str | None = Field(default=None, max_length=100)

    @field_validator("request_id")
    @classmethod
    def request_id_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("请求编号不能为空")
        return value

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("标题不能为空白")
        return value

    @field_validator("draft_id")
    @classmethod
    def draft_id_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("草稿编号不能为空白")
        return value

    @field_validator("confirmation_id")
    @classmethod
    def confirmation_id_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("确认单编号不能为空白")
        return value

    @field_validator("platform_category")
    @classmethod
    def platform_category_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("平台类目不能为空白（新建草稿必须指明选哪个类目）")
        return value

    @field_validator("steps")
    @classmethod
    def steps_unique(cls, value: list[StepName] | None) -> list[StepName] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("步骤列表不能为空")
        if len(set(value)) != len(value):
            raise ValueError("步骤不能重复")
        return value

    @field_validator("main_image_paths")
    @classmethod
    def main_paths_are_usable(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("主图路径不能为空白")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("主图里有重复文件，重复上传会让同一张图占两个槽位")
        if len(cleaned) > 5:
            raise ValueError("主图最多 5 张（平台就 5 个主图槽）")
        return cleaned

    @field_validator("detail_image_paths")
    @classmethod
    def detail_paths_are_usable(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("详情图路径不能为空白")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("详情图里有重复文件，重复上传会把同一屏插两遍")
        return cleaned

    @field_validator("category_attributes")
    @classmethod
    def category_values_are_usable(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        if len(value) > 40:
            raise ValueError("类目属性一次最多写 40 条")
        cleaned: dict[str, str] = {}
        for name, item in value.items():
            key = str(name).strip()
            if not key:
                raise ValueError("类目属性名不能为空白")
            # 值必须是字符串：这里刻意不接受数字/布尔，免得调用方塞进来一个
            # 平台根本不认的类型，到了页面上才炸。
            if not isinstance(item, str):
                raise ValueError(f"类目属性「{key}」的值必须是字符串")
            if not item.strip():
                raise ValueError(f"类目属性「{key}」的值不能为空白")
            cleaned[key] = item.strip()
        return cleaned

    @model_validator(mode="after")
    def create_draft_intent_is_unambiguous(self):
        """新建草稿的意图必须自洽，两种模式不能混着说。

        这一条挡的是最要命的一类调用错误：`create_draft=true` 却带着 draft_id
        （调用方以为"在已有草稿上接着建"），或者反过来，`create_draft=false`
        却给了 platform_category（调用方以为给了类目就会新建）。两边都不报错的话，
        结果是一个**静默的错位**：要么写错草稿，要么类目被无声忽略。
        """
        if self.create_draft:
            if self.draft_id:
                raise ValueError(
                    "create_draft=true 时 draft_id 必须留空 —— 草稿号是保存那一刻"
                    "平台分配的；要写已有草稿请把 create_draft 关掉")
            if not self.platform_category:
                raise ValueError("create_draft=true 必须给 platform_category（选哪个类目）")
            if not self.product_type:
                raise ValueError(
                    "create_draft=true 必须给 product_type（现货 / 加工定制）——"
                    "它决定平台渲染哪一套发布表单，两套的必填项不一样")
            return self
        if self.platform_category or self.product_type:
            raise ValueError(
                "platform_category / product_type 只在 create_draft=true 时有效；"
                "写已有草稿时给它们只会造成'以为会新建'的误解")
        if self.steps and "create_draft" in self.steps:
            raise ValueError(
                "步骤里写了 create_draft，但开关没打开；要新建草稿请显式设置 create_draft=true")
        return self

    @model_validator(mode="after")
    def acknowledgements_match_the_intent(self):
        # 三个确认项必须和真实意图对得上，不能互相矛盾：
        #   * 要发布 → 必须 acknowledge_publish（且不需要再说"确保不发布"）；
        #   * 只存草稿 → 必须 acknowledge_no_publish；
        #   * 步骤里写了 publish 却没打开开关 → 直接拒，别让它静默地被降级成"不发布"。
        if self.publish:
            if not self.acknowledge_publish:
                raise ValueError("发布是不可逆动作，必须先单独确认（acknowledge_publish）")
            return self
        if self.steps and "publish" in self.steps:
            raise ValueError("步骤里写了 publish，但 publish 开关没打开；要发布请显式设置 publish=true")
        if self.save_draft and not self.acknowledge_no_publish:
            raise ValueError("保存草稿必须先确认本流程不会发布商品")
        return self

    def ordered_steps(self) -> tuple[StepName, ...]:
        if self.steps is None:
            ordered = DEFAULT_STEPS
        else:
            wanted = set(self.steps)
            ordered = tuple(step for step in DEFAULT_STEPS if step in wanted)
        # 新建草稿永远排在最前：后面的每一步都依赖"页面上已经有一张可写的表单"。
        if self.create_draft:
            ordered = ("create_draft",) + ordered
        # 发货时间只在**调用方给了值**时才出现。不给就不进步骤表 —— 它是承诺，
        # 没有默认值，也不该在回执里显示成"跳过了一步本来该做的事"。
        # 位置紧跟价格数量：平台上它们同属交易信息那一块。
        if self.mapping is not None and self.mapping.delivery_time:
            ordered = _insert_after(ordered, "single_sku", "delivery_time")
        # 发布永远排在最后：它是不可逆的动作，必须在所有写入、读回和比对之后。
        if self.publish and "publish" not in ordered:
            ordered = ordered + ("publish",)
        return ordered


def _insert_after(steps: tuple[StepName, ...], anchor: str,
                  step: StepName) -> tuple[StepName, ...]:
    """把 `step` 插在 `anchor` 之后；`anchor` 不在列表里就追加到最后。

    写成一个小函数是为了"顺序只有一处定义"：锚点名字只出现一次，
    将来改顺序不会出现两处不一致。
    """
    if step in steps:
        return steps
    if anchor not in steps:
        return steps + (step,)
    index = steps.index(anchor) + 1
    return steps[:index] + (step,) + steps[index:]


class BrowserRunPlan(BaseModel):
    """What the worker is allowed to touch, resolved before any browser action."""

    model_config = ConfigDict(extra="forbid")

    draft_id: str
    category_id: str | None = None
    title: str | None = None
    main_image_path: str | None = None
    main_image_sha256: str | None = None
    steps: list[str]
    save_draft: bool
    blocked_reasons: list[str] = Field(default_factory=list)
