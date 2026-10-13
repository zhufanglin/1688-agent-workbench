from typing import Literal

from pydantic import BaseModel, Field

NAME = "product_image_generate"
TITLE = "生成商品图片"
VERSION = "1.0.0"
RISK_LEVEL = "medium"
DEFAULT_MODEL_MODE = "manual-glm"
HANDLER_TYPE = "image"
INSTRUCTIONS = "通过 Image 2 为已规划的素材槽位生成或编辑一个版本，生成后必须等待人工采用。"


class Input(BaseModel):
    task_id: str
    slot_key: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    size: Literal["1024x1024", "1536x1024", "1024x1536"]
    quality: Literal["low", "medium", "high"]
    reference_file_ids: list[str] = Field(default_factory=list)


class Output(BaseModel):
    image_call_id: str
    file_id: str
    slot_key: str
    version: int
    accepted: bool
    usage: dict

