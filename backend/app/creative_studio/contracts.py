from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel): model_config=ConfigDict(extra='forbid')


class Reference(Strict):
    file_id: str=Field(pattern=r'^[a-f0-9]{32}$')
    role: Literal['product','style','model']='product'
    note: str=Field(default='',max_length=180)


class Handoff(Strict):
    brief: str=Field(min_length=1,max_length=3000)
    references: list[Reference]=Field(default_factory=list,max_length=4)


class Request(Strict):
    request_id: str=Field(min_length=1,max_length=100)
    brief: str=Field(min_length=1,max_length=3000)
    references: list[Reference]=Field(default_factory=list,max_length=4)
    template_id: str='auto'
    skill_id: str='auto'
    asset_type: str='auto'
    model_id: Literal['image25','seedream-5-lite','seedream-4-5','seedream-4-0']='image25'
    size: str='1024x1024'
    # 这里原本还有 copy_mode / copy_text（画面文案）。
    # 2026-09-16 按用户要求删除：那是**独立于需求的第二个真相来源**，
    # 需求写"下面写限时5折"、面板却停在"不添加文案"时，提示词里两句话同时出现，
    # 而且**面板赢、用户看不见**。现在文案一律由 `copy.derive_copy(brief)` 从需求推导，
    # 契约里不再接受客户端指定 —— 少一个能跟需求打架的入口。
    ai_plan: bool=True
    auto_review: bool=False
    max_iterations: int=Field(default=0,ge=0,le=2)
    parent_id: str | None=Field(default=None,pattern=r'^[a-f0-9]{32}$')
    parent_output_id: str | None=Field(default=None,pattern=r'^[a-f0-9]{32}$')
    edit_instruction: str=Field(default='',max_length=1500)

    @model_validator(mode='after')
    def consistent(self):
        if not self.brief.strip(): raise ValueError('请写一句制作需求')
        if len({r.file_id for r in self.references})!=len(self.references): raise ValueError('同一图片只需上传一次')
        if self.max_iterations and not self.auto_review: raise ValueError('自动修正需要开启检查')
        if self.parent_id and (not self.parent_output_id or not self.edit_instruction.strip()): raise ValueError('修改图片需选定原版本并填写修改要求')
        if not self.parent_id and (self.parent_output_id or self.edit_instruction): raise ValueError('缺少原始任务')
        return self


class Approval(Strict): revision:int=Field(ge=1,strict=True)


class Accept(Approval): output_id:str=Field(pattern=r'^[a-f0-9]{32}$')

class PolishRequest(Strict):
    brief: str=Field(min_length=1,max_length=3000)
    # 参考图可选：带了就一起发给模型，让润色"贴合"这件商品，也能写出图上看得见的事实；
    # 不带就是纯文字的整理。
    references: list[Reference]=Field(default_factory=list,max_length=4)
