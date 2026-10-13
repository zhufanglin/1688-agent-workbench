from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import json
import os
from dotenv import dotenv_values
from .compiler import ROOT


@dataclass
class Settings:
    image_key: str = field(default='',repr=False)
    image_base: str = 'https://api.hanhegufei.online/v1'
    image_model: str = 'gpt-image-2.5'
    vision_key: str = field(default='',repr=False)
    vision_base: str = 'https://ark.cn-beijing.volces.com/api/v3'
    vision_model: str = 'doubao-seed-2-0-lite-260428'
    ark_key: str = field(default='',repr=False)
    ark_base: str = 'https://ark.cn-beijing.volces.com/api/v3'

    @classmethod
    def load(cls):
        old=dotenv_values(ROOT.parent/'1688-agent-workbench/backend/.env')
        tested=dotenv_values(ROOT.parent/'独立生图测试/api-runner/.env')
        own=dotenv_values(Path(os.environ.get('STUDIO_ENV_FILE',ROOT/'.env')))
        def value(name,default=''): return os.environ.get('STUDIO_'+name) or own.get(name) or default or ''
        return cls(image_key=value('IMAGE_KEY',tested.get('OPENAI_API_KEY') or old.get('ECOMMERCE_IMAGE_KEY')),
            image_base=value('IMAGE_BASE_URL',tested.get('OPENAI_BASE_URL') or old.get('ECOMMERCE_IMAGE_BASE_URL') or cls.image_base),
            image_model=value('IMAGE_MODEL',tested.get('OPENAI_IMAGE_MODEL') or old.get('ECOMMERCE_IMAGE_MODEL') or cls.image_model),
            vision_key=value('VISION_KEY',old.get('ECOMMERCE_VISION_KEY') or old.get('ARK_API_KEY')),
            vision_base=value('VISION_BASE_URL',old.get('ECOMMERCE_VISION_BASE_URL') or cls.vision_base),
            vision_model=value('VISION_MODEL',old.get('ECOMMERCE_VISION_MODEL') or cls.vision_model),
            ark_key=value('ARK_KEY',old.get('ARK_API_KEY')),ark_base=value('ARK_BASE_URL',old.get('ARK_BASE_URL') or cls.ark_base))

    @classmethod
    def from_workbench(cls, settings):
        """从**工作台的 Settings** 取密钥与地址（并入后唯一的配置来源）。

        为什么必须有这个：原版 `load()` 按"创作台与工作台是同级的两个目录"去找 .env
        （`ROOT.parent/'1688-agent-workbench/backend/.env'`）。部署到服务器后
        `/opt/1688-agent/` 的**父目录里没有工作台目录**，那条路径解析成空，
        密钥就全空了 —— 本地好好的、一上线就"模型不可用"。这里直接吃工作台配置，
        与目录结构解耦。

        优先级与原版一致：视觉/ARK 用 `ECOMMERCE_VISION_KEY`，没有就退回 `ARK_API_KEY`。
        """
        def secret(value):
            return value.get_secret_value() if hasattr(value, 'get_secret_value') else (value or '')

        return cls(
            image_key=secret(getattr(settings, 'ecommerce_image_key', None)),
            image_base=getattr(settings, 'ecommerce_image_base_url', '') or cls.image_base,
            image_model=getattr(settings, 'ecommerce_image_model', '') or cls.image_model,
            vision_key=(secret(getattr(settings, 'ecommerce_vision_key', None))
                        or secret(getattr(settings, 'ark_api_key', None))),
            vision_base=getattr(settings, 'ecommerce_vision_base_url', '') or cls.vision_base,
            vision_model=getattr(settings, 'ecommerce_vision_model', '') or cls.vision_model,
            ark_key=secret(getattr(settings, 'ark_api_key', None)),
            ark_base=getattr(settings, 'ark_base_url', '') or cls.ark_base,
        )

    def revision(self):
        # One-way version detects a configuration change without exposing credentials.
        return hashlib.sha256(json.dumps(self.__dict__,sort_keys=True).encode()).hexdigest()[:24]

    def models(self):
        return [dict(id='image25',label=self.image_model,ready=bool(self.image_key),sizes=['1024x1024','1440x1800','1440x3120'],max_references=4,verified_sizes=['1024x1024','1440x1800','1440x3120']),
            *[dict(id=i,label=l,ready=bool(self.ark_key),sizes=s,max_references=4,verified_sizes=[]) for i,l,s in [
                ('seedream-5-lite','Seedream 5.0 Lite',['2048x2048','1440x3120']),
                ('seedream-4-5','Seedream 4.5',['2048x2048','1440x3120']),
                ('seedream-4-0','Seedream 4.0',['1024x1024','2048x2048','1440x3120'])]]]

    def model(self,ident):
        if ident=='image25': return self.image_key,self.image_base,self.image_model,'openai'
        names={'seedream-5-lite':'doubao-seedream-5-0-260128','seedream-4-5':'doubao-seedream-4-5-251128','seedream-4-0':'doubao-seedream-4-0-250828'}
        return self.ark_key,self.ark_base,names[ident],'ark'
