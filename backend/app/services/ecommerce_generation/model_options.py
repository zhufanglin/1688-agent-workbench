"""Image-provider options only. No changes to planning, skills or review."""
from typing import Literal

ModelId = Literal['configured-default', 'seedream-5-lite', 'seedream-4-5', 'seedream-4-0']
MODELS = {
 'seedream-5-lite': ('Seedream 5.0 Lite', 'doubao-seedream-5-0-260128'),
 'seedream-4-5': ('Seedream 4.5', 'doubao-seedream-4-5-251128'),
 'seedream-4-0': ('Seedream 4.0', 'doubao-seedream-4-0-250828'),
}

def sizes(model_id, image_type):
 if image_type=='detail': return ['1440x3120']
 if model_id=='configured-default': return ['1024x1024']
 return ['1024x1024','2048x2048'] if model_id=='seedream-4-0' else ['2048x2048']

def select_settings(settings, model_id):
 result=settings.model_copy(deep=True)
 if model_id=='configured-default': return result
 if model_id not in MODELS: raise ValueError('未知生图模型')
 return result.model_copy(update={
  'ecommerce_image_model': MODELS[model_id][1], 'ecommerce_image_provider':'ark',
  'ecommerce_image_key':settings.ark_api_key, 'ecommerce_image_base_url':settings.ark_base_url,
 })

def catalog(settings):
 return [{'id':ident,'label':settings.ecommerce_image_model+'（默认）' if ident=='configured-default' else MODELS[ident][0],
          'ready':bool(settings.ecommerce_image_key if ident=='configured-default' else settings.ark_api_key),
          'sizes':{kind:sizes(ident,kind) for kind in ('main','detail','sku')}}
         for ident in ['configured-default',*MODELS]]
