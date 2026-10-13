"""创作台并入工作台：设计库与编译器的口径。

这不只是"能不能读到文件"的测试，锁的是三件容易在合并里悄悄坏掉的事：
  1. **两份设计库并存、不许互相覆盖**（工作台的 `template-library-v4` 与并入的
     `studio-design-xinghe-v2`）；
  2. **溯源与许可证**必须跟着资产走（MIT 要求署名；`source_hash` 是"改没改过"的判据）；
  3. **预演不花钱**：把需求编成提示词不调用模型、不写平台。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services import creative_catalog


def test_catalog_keeps_upstream_version_and_provenance():
    """版本号是**拼接**出来的，不是覆盖 —— 上游版本要留着，才能查出这份数据是哪一版。"""
    data = creative_catalog.catalog()
    assert data['version'] == 'studio-design-xinghe-v2:merged-v1'
    assert data['upstream_version'] == 'studio-design-xinghe-v2'
    assert data['library'] == 'studio-design'
    assert len(data['templates']) == 25
    assert len(data['skills']) == 5

    for item in data['templates']:
        assert item['license'] == 'MIT'
        assert item['source'].startswith('https://github.com/')
        assert len(item['source_hash']) == 64, '每条资产都要有可核对的内容哈希'
        assert item['label'] and item['group']
    for item in data['skills']:
        assert item['license'] == 'MIT'
        assert len(item['source_hash']) == 64
        assert item['subtypes'], '技能必须给出画面类型，否则界面上没法选'


def test_a_short_label_table_is_refused_instead_of_silently_truncating(monkeypatch):
    """模板数与展示名表对不上时必须报错。

    上游这两张表是手写的、按文件名字典序一一对应。模板增删而表没跟上时，
    `zip` 会**静默截断** —— 表现成"少了几张模板"，非常难查。宁可不给清单。
    """
    monkeypatch.setattr(creative_catalog, 'LABELS', creative_catalog.LABELS[:3])
    with pytest.raises(ValueError) as error:
        creative_catalog.template_data()
    assert '对不上' in str(error.value)


def test_xinghe_snapshot_self_check():
    """星河快照带 `content_sha256` 自校验：这份内容会被拼进提示词，改了必须知道。"""
    data = creative_catalog.strategy('main')
    assert data['content'].strip()
    assert creative_catalog.instructions(data).strip()


def test_compile_design_composes_a_prompt_without_calling_anything():
    """纯文本编排：给出提示词 + 选中项 + 溯源，不碰模型。"""
    result = creative_catalog.compile_design({
        'brief': '以超现实云朵为主题做一张社媒海报',
        'size': '1440x1800',
        'references': [{'role': 'product', 'note': '正面图'}],
    })
    assert result['selection']['template_id'] == 'creative-concept'
    assert result['selection']['skill_id'] == 'social-post'
    assert '用户需求：以超现实云朵为主题做一张社媒海报' in result['prompt']
    assert '参考图1：商品实拍' in result['prompt']
    provenance = result['provenance']
    assert provenance['version'] == 'studio-design-xinghe-v2:merged-v1'
    assert len(provenance['prompt_hash']) == 64
    assert provenance['template_file'].startswith('skills')
    assert provenance['skill_file'].startswith('skills')


@pytest.mark.parametrize('case,expected', [
    ({'brief': '做张白底主图', 'asset_type': 'primary', 'template_id': 'hero-image',
      'copy_mode': 'exact', 'copy_text': '限时5折'}, '白底主图不支持营销叠加文案'),
    ({'brief': '做张主图', 'asset_type': 'primary', 'template_id': 'lifestyle-scene'},
     '冲突'),
    ({'brief': '随便做点啥', 'template_id': '并不存在的模板'}, '未知模板'),
    ({'brief': ''}, '请写一句制作需求'),
])
def test_product_judgements_still_fire(case, expected):
    """这几条是产品判断，不是格式检查 —— 合并时最容易为了"能跑"被删掉。"""
    with pytest.raises(ValueError) as error:
        creative_catalog.compile_design(case)
    assert expected in str(error.value)


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        _env_file=None, database_url=f'sqlite:///{tmp_path / "test.db"}',
        storage_dir=tmp_path / 'storage', frontend_dist_dir=tmp_path / 'dist',
        internal_access_token='test-only', safety_hash_secret='test-only',
        ark_api_key=None)
    app = create_app(settings)
    with TestClient(app) as http:
        assert http.post('/api/session',
                         json={'access_token': 'test-only'}).status_code == 200
        yield http


def test_creative_catalog_needs_a_session_and_coexists_with_the_other_library(client):
    """新库要挂在工作台的会话之下，而且**不能覆盖工作台自己那份库**。"""
    own = client.get('/api/templates').json()
    merged = client.get('/api/creative-catalog').json()

    assert merged['version'] == 'studio-design-xinghe-v2:merged-v1'
    assert own['version'] != merged['version'], '两份库不可能是同一份'
    assert len(merged['templates']) == 25
    # 两份库的模板 id 不重叠：真并成一份时要显式做映射，不能让同名项互相盖掉
    assert not ({item['id'] for item in own['templates']}
                & {item['id'] for item in merged['templates']})

    # 没有会话就不给（新接口不能绕过登录）：换一个**不带会话 cookie** 的客户端。
    # 注意这里**不能**用 `with TestClient(...)` —— 那会再跑一次 lifespan，
    # 也就是再初始化一次服务（同一个 storage 上的锁文件已经被占），直接 PermissionError。
    # 不用 with 就不会触发 lifespan，正好模拟"另一个没登录的人"。
    anonymous = TestClient(client.app)
    assert anonymous.get('/api/creative-catalog').status_code in (401, 403)


def test_creative_preview_returns_the_prompt_and_spends_nothing(client):
    """预演接口：给出提示词，**不调用模型**。真正的花费在"拿它去生图"那一步。"""
    response = client.post('/api/creative-preview', json={
        'brief': '给保温杯做一张卖点信息图',
        'template_id': 'infographic',
        'references': [],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['prompt']
    assert body['selection']['template_id'] == 'infographic'
    # 没有真实商品图时必须写明这是概念设计
    assert '概念设计' in body['prompt']

    bad = client.post('/api/creative-preview', json={'brief': 'x', 'template_id': '无此模板'})
    assert bad.status_code == 422
    # 错误体是统一包过的形状（{"error":{...}}），别按 detail 取。
    import json as _json
    assert '未知模板' in _json.dumps(bad.json(), ensure_ascii=False)
