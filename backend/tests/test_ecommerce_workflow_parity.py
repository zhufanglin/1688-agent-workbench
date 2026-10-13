"""Changing the image backend must not influence the shared design workflow."""
import json
from types import SimpleNamespace

from app.config import Settings
from app.services.ecommerce_generation.contracts import JobRequest
from app.services.ecommerce_generation.provider import Providers
from app.services.ecommerce_generation.engine import image_prompt, correction


def test_all_image_models_receive_identical_planning_and_generation_context(tmp_path):
    transcripts = []
    for model in ('configured-default', 'seedream-5-lite', 'seedream-4-5', 'seedream-4-0'):
        calls = []
        planned = {'category': 'electronics', 'identity': ['白色鼠标'], 'unknowns': [],
                   'art_direction': '清晰产品特写',
                   'copy': [{'id': f'copy{i}', 'text': f'外观展示{i}', 'role': 'body'} for i in range(10)]}
        def respond(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(output_text=json.dumps(planned), usage=None)
        settings = Settings(_env_file=None, internal_access_token='test', safety_hash_secret='test')
        provider = Providers(settings, vision_client=SimpleNamespace(responses=SimpleNamespace(create=respond)), image_client=object())
        request = JobRequest(request_id=model, model_id=model, generation_mode='text',
                             brief='生成白色鼠标详情图', image_type='detail', size='1440x3120', max_iterations=3)
        root = tmp_path / model
        root.mkdir()
        plan = provider.plan(root / 'plan-call', request, None)
        transcripts.append((calls, image_prompt(request, plan, request.size), correction(request, plan, {'issues': ['错字']})))
    assert all(item == transcripts[0] for item in transcripts[1:])
