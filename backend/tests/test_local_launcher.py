"""Run launcher preflight from another cwd without a real server or credentials."""
from pathlib import Path
import json
import shutil
import subprocess
import sys


def test_local_launcher_uses_existing_pilot_without_login(monkeypatch):
    import run_workbench
    import app.config
    import app.main
    import uvicorn
    captured = {}
    monkeypatch.setattr(sys, 'argv', ['run_workbench.py'])
    monkeypatch.setattr(Path, 'is_file', lambda self: True)
    monkeypatch.setattr(run_workbench.os, 'chdir', lambda _: None)
    monkeypatch.setattr(app.config, 'Settings', lambda **kw: captured.update(kw) or kw)
    monkeypatch.setattr(app.main, 'create_app', lambda settings: settings)
    monkeypatch.setattr(uvicorn, 'run', lambda app, **kw: captured.update(kw))
    run_workbench.main()
    assert captured['session_required'] is False
    assert captured['host'] == '127.0.0.1'
    assert captured['frontend_next_dist_dir'] is None


def test_launcher_defaults_to_original_workbench_without_runninghub_build(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'run_workbench.py'
    backend = tmp_path / 'deployment' / '1688-agent-workbench' / 'backend'
    backend.mkdir(parents=True)
    assert source.is_file(), 'local launcher is missing'
    shutil.copyfile(source, backend / source.name)
    old = backend.parent / 'dist'
    new = backend.parent.parent / 'runninghub-clone' / 'dist' / 'client'
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder/'index.html').write_text('<main>test shell</main>')

    def check(*args):
        return subprocess.run([sys.executable, str(backend/source.name), '--check', *args], cwd=tmp_path, capture_output=True, text=True)

    result = check()
    assert result.returncode == 0, result.stderr
    assert Path(json.loads(result.stdout)['frontend']) == old
    result = check('--legacy')
    assert result.returncode == 0, result.stderr
    assert Path(json.loads(result.stdout)['frontend']) == old
    (new/'index.html').unlink()
    assert check().returncode == 0, 'original workbench must not depend on discarded reference UI'
    assert check('--legacy').returncode == 0
    (old/'index.html').unlink()
    assert check().returncode != 0, 'must report missing original build rather than switch to reference UI'
