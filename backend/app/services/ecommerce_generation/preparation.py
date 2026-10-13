"""Non-executing migration contract. Engine presets are NOT provider certification."""
from hashlib import sha256
import json
from typing import Literal

from pydantic import Field
from .contracts import Strict
from .design_strategy import catalog as strategy_catalog, ROUTES


class Reference(Strict):
    file_id: str = Field(min_length=1, max_length=100)
    role: Literal['product', 'style', 'model']


class Preparation(Strict):
    generation_mode: Literal['reference', 'text'] = 'reference'
    brief: str = Field(default='', max_length=3000)
    image_type: Literal['main', 'detail', 'sku'] = 'main'
    size: str = Field(default='', max_length=30)
    model_id: str = Field(default='configured-default', min_length=1, max_length=100)
    references: list[Reference] = Field(default_factory=list, max_length=6)
    sku_label: str = Field(default='', max_length=80)
    confirmed_facts: list[str] = Field(default_factory=list, max_length=20)
    skill_id: str | None = Field(default=None, max_length=100)


def configuration_revision(settings):
    # Explicit allowlist: never hash or expose credentials. Bump protocol for code options.
    values={name:getattr(settings,name) for name in (
        'ecommerce_image_model','ecommerce_vision_model','ecommerce_image_base_url',
        'ecommerce_vision_base_url','ecommerce_generation_enabled')}
    values['execution_protocol']='ecommerce-approval-v2:explicit-generation-mode:retries=0:vision_tokens=6500:planning_calls=2:image_n=1:quality=high:output=png:vision_timeout=150:image_timeout=240'
    values['design_protocol']='buyer-copy-v2:regional-repair:explicit-stop-reason'
    values['design_strategies']=strategy_catalog()
    if settings.ecommerce_image_provider != 'openai':
        values['image_provider']=settings.ecommerce_image_provider
    return sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()


def capabilities(settings):
    from app.services.visual_skill_profiles import PROFILE_RESOURCES
    model = settings.ecommerce_image_model
    # No credentials/URLs in the public contract. Revision is advisory, not an approval token.
    revision = configuration_revision(settings)
    return {
        'contract_version': 'image-preparation-v1',
        'design_strategies': strategy_catalog(),
        'model': {'id': 'configured-default', 'request_model': model,
                  'configuration_revision': revision, 'verification': 'unchecked'},
        'execution_ready': False,
        'approval_available': True,
        'review_available': True,
        'types': {
            'main': {'label': '主图', 'sizes': ['1024x1024']},
            'detail': {'label': '详情长图', 'sizes': ['1440x3120']},
            'sku': {'label': 'SKU图', 'sizes': ['1024x1024']},
        },
        'reference_roles': ['product'],
        'generation_modes': ['reference', 'text'],
        'max_product_references': 1,
        'skills': [{'id': name, 'legacy_status': 'design_profile',
                    'ecommerce_status': 'automatic_design_rules' if name in ROUTES.values() else 'not_integrated'} for name in PROFILE_RESOURCES],
        'notice': '参数检查不生成图片。尺寸为现有引擎请求值，供应商能力仍待实测；创建任务后须人工批准才执行，自动质检不等于人工验收。',
    }


def prepare(payload, settings):
    catalog = capabilities(settings)
    issues = []
    def issue(field, code, message):
        issues.append({'field': field, 'code': code, 'message': message})
    if not payload.brief.strip():
        issue('brief', 'brief_required', '请描述这张图片的制作需求。')
    if payload.model_id != catalog['model']['id']:
        issue('model_id', 'model_unavailable', '该模型未登记，不能自动切换到其他模型。')
    if payload.size not in catalog['types'][payload.image_type]['sizes']:
        issue('size', 'unsupported_size', '当前引擎尚未接入此用途下的所选尺寸；原选择保留，不自动缩放。')
    products = [ref for ref in payload.references if ref.role == 'product']
    if payload.generation_mode == 'reference' and not products:
        issue('references', 'product_required', '参考图生图需要一张商品原图；请添加原图或明确选择纯文生图。')
    if payload.generation_mode == 'text' and payload.references:
        issue('references', 'text_references_forbidden', '纯文生图不能附带参考图；请移除参考图或切回参考图生图。')
    if len(products) > 1:
        issue('references', 'too_many_product_references', '当前引擎只接收一张商品原图，请明确选择。')
    if any(ref.role != 'product' for ref in payload.references):
        issue('references', 'unsupported_reference_role', '当前电商引擎未接入风格图或模特图；不会将它们当作商品图或静默丢弃。')
    if len({ref.file_id for ref in payload.references}) != len(payload.references):
        issue('references', 'duplicate_reference', '同一文件不能重复指定角色。')
    if payload.image_type == 'sku' and not payload.sku_label.strip():
        issue('sku_label', 'sku_label_required', '请填写用户已确认的 SKU 规格名称，不能推断规格。')
    if any(not fact.strip() or len(fact) > 300 for fact in payload.confirmed_facts):
        issue('confirmed_facts', 'invalid_facts', '每项已确认资料须为非空文字且不超过300字。')
    if payload.skill_id and payload.skill_id!=ROUTES.get(payload.image_type):
        issue('skill_id', 'skill_not_integrated', '此电商引擎尚未接入指定 Skill；不会假装已经使用。')
    return {'valid': not issues, 'execution_ready': False, 'issues': issues,
            'normalized': payload.model_dump(), 'model': catalog['model'],
            'notice': catalog['notice']}
