"""Task-specific missing-fact policy, in addition to typed Skill inputs."""
ASSET_OPTIONAL_GROUPS = (
    frozenset({'价格','产品价格','价格信息','单价','price'}),
    frozenset({'生产厂家','厂家','厂商','生产厂家信息','manufacturer'}),
    frozenset({'供应商','supplier'}),
    frozenset({'保温时长','保温时间','保温性能','保温效果','heat_retention'}),
    frozenset({'认证','认证证书','检测报告','certification'}),
)


def required_product_facts(workflow_key, missing_fields, request_text):
    """Unknown labels fail closed; explicit mentions keep optional facts required.

    Mention detection is conservative: even negated mentions may retain a question.
    """
    if workflow_key != 'product_asset_workflow':
        return list(missing_fields)
    text = str(request_text).casefold()
    required = []
    for field in missing_fields:
        label = str(field).strip().casefold()
        group = next((group for group in ASSET_OPTIONAL_GROUPS if label in group), None)
        if group is None or any(alias.casefold() in text for alias in group):
            required.append(field)
    return required


def product_task_rules(workflow_key):
    if workflow_key == 'product_asset_workflow':
        return ('当前任务是商品视觉素材。仅追问影响商品身份、外观和本次明确要求的参数。'
                '价格、厂家、供应商、保温时长、认证为默认选填，除非本次明确需要。'
                '未知值仍列在missing_fields，不编造值或证据；后端决定哪些缺项阻塞执行。')
    return '按当前商品资料或上架草稿任务整理，只追问本任务必要信息，缺失事实原样标记，不编造性能或认证。'
