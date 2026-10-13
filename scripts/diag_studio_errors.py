"""在服务器上诊断两个报错：跨站写入 403、gpt-image-2.5 未配置。

只读取与复现，不改任何东西。凭据只在进程内使用，不打印。
"""

from __future__ import annotations

import pathlib

import httpx

ENV = {}
for _line in pathlib.Path('/opt/1688-agent/backend/.env').read_text(encoding='utf-8').splitlines():
    _line = _line.strip()
    if _line and not _line.startswith('#') and '=' in _line:
        _k, _, _v = _line.partition('=')
        ENV[_k.strip()] = _v.strip().strip('"').strip("'")

PUBLIC = 'http://8.163.59.118:8080'


def main() -> None:
    with httpx.Client(base_url=PUBLIC, timeout=60) as client:
        login = client.post('/api/session', json={
            'username': ENV.get('LOGIN_USERNAME'), 'password': ENV.get('LOGIN_PASSWORD')})
        print('登录:', login.status_code)

        # 浏览器发 POST 时一定带 Origin。用它复现。
        browser = {'Origin': PUBLIC, 'Referer': PUBLIC + '/studio/'}
        without = client.post('/studio/api/jobs', json={})
        with_origin = client.post('/studio/api/jobs', json={}, headers=browser)
        print('POST /studio/api/jobs  不带 Origin →', without.status_code)
        print('POST /studio/api/jobs  带 Origin   →', with_origin.status_code,
              with_origin.text[:80].replace('\n', ' '))
        own = client.post('/api/files', headers=browser)
        print('POST /api/files（工作台自己的）带 Origin →', own.status_code)

        # 直连应用（绕过 nginx）看 Host 差异是否是唯一变量
        local = httpx.Client(base_url='http://127.0.0.1:8131', timeout=60)
        local.cookies = client.cookies
        direct = local.post('/studio/api/jobs', json={}, headers={'Origin': PUBLIC})
        print('绕过 nginx 直连 8131 带同样 Origin →', direct.status_code)

        catalog = client.get('/studio/api/catalog').json()
        print('\n模型清单（ready 表示这把钥匙有没有）：')
        for item in catalog.get('models', []):
            print(f"  {item['id']:<18} {item['label']:<18} ready={item['ready']}")
        print('planning_ready（文字模型）:', catalog.get('planning_ready'))
        print('scope:', catalog.get('scope'))


if __name__ == '__main__':
    main()
