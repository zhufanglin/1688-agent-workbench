"""真机验证：创作台并入后的两个接口（`/api/creative-catalog`、`/api/creative-preview`）。

会话已过期，所以从这里登录一次。**凭据只在进程内读取，不打印** ——
输出里只出现 HTTP 状态与接口返回的关键字段。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
APP = 'http://127.0.0.1:8131'


def credentials() -> dict[str, str]:
    """.env 在 backend/ 下。两道门互斥：设了账号就走进账号那道，否则走令牌那道。"""
    values: dict[str, str] = {}
    for candidate in (ROOT / 'backend' / '.env', ROOT / '.env'):
        if not candidate.exists():
            continue
        for line in candidate.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, _, value = line.partition('=')
            values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return values


def main() -> None:
    values = credentials()
    username = values.get('LOGIN_USERNAME')
    password = values.get('LOGIN_PASSWORD')
    token = values.get('INTERNAL_ACCESS_TOKEN')
    print('账号已配置:', bool(username), '| 令牌已配置:', bool(token))
    with httpx.Client(base_url=APP, timeout=60) as client:
        # 两道门互斥：只送配置了的那一组，别两个都送（后端对并存是拒绝的）。
        payload = ({'username': username, 'password': password} if username
                   else {'access_token': token})
        login = client.post('/api/session', json=payload)
        print('登录:', login.status_code)
        if login.status_code != 200:
            print('登录失败，跳过真机验证。', login.text[:160])
            return

        catalog = client.get('/api/creative-catalog')
        print('并入库 /api/creative-catalog:', catalog.status_code)
        data = catalog.json()
        print('  版本:', data['version'], '| 上游:', data['upstream_version'], '| 库:', data['library'])
        print('  模板:', len(data['templates']), '| 技能:', len(data['skills']),
              '| 许可证:', sorted({t['license'] for t in data['templates']}))
        print('  示例:', data['templates'][0]['id'], '/', data['templates'][0]['label'],
              '| 来源:', data['templates'][0]['source'])

        own = client.get('/api/templates').json()
        print('  工作台原有库 /api/templates 版本:', own['version'],
              '| 模板:', len(own['templates']),
              '| 两份 id 是否重叠:', bool({t['id'] for t in own['templates']}
                                          & {t['id'] for t in data['templates']}))

        preview = client.post('/api/creative-preview', json={
            'brief': '以超现实云朵为主题做一张社媒海报', 'size': '1440x1800',
            'references': [{'role': 'product', 'note': '正面图'}],
        })
        print('预演 /api/creative-preview:', preview.status_code)
        body = preview.json()
        print('  选中:', body['selection'])
        print('  溯源:', body['provenance']['template_file'])
        print('  提示词长度:', len(body['prompt']), '| prompt_hash:', body['provenance']['prompt_hash'][:12])

        bad = client.post('/api/creative-preview', json={'brief': 'x', 'template_id': '无此模板'})
        print('坏参数的返回:', bad.status_code, '|', json.dumps(bad.json(), ensure_ascii=False)[:90])


if __name__ == '__main__':
    main()
