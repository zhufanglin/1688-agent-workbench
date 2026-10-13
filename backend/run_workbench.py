"""Local single-process launcher for the original workbench."""
import argparse
import json
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description='Start the local 1688 workbench; never publishes externally.')
    parser.add_argument('--legacy', action='store_true', help='Compatibility alias; the original workbench is now the default')
    parser.add_argument('--check', action='store_true', help='Check build paths only; no config, database or server is loaded')
    args = parser.parse_args()
    backend = Path(__file__).resolve().parent
    legacy = backend.parent / 'dist'
    selected = legacy
    if not (selected/'index.html').is_file():
        parser.exit(2, f'Frontend build missing: {selected}. Build it first; no automatic fallback.\n')
    if args.check:
        print(json.dumps({'frontend': str(selected), 'legacy': str(legacy), 'url': 'http://127.0.0.1:8131'}, ensure_ascii=True))
        return
    os.chdir(backend)
    from app.config import Settings
    from app.main import create_app
    import uvicorn
    # This launcher binds to loopback only and reuses the existing pilot data.
    # Normal deployments keep Settings.session_required=True.
    settings = Settings(session_required=True, login_username="admin", login_password="admin123", frontend_dist_dir=legacy, frontend_next_dist_dir=None)
    uvicorn.run(create_app(settings), host='127.0.0.1', port=8131)


if __name__ == '__main__':
    main()
