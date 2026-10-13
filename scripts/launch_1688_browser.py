# -*- coding: utf-8 -*-
"""1688 CDP browser launcher.

Fixes the working connection method validated on 2026-09-13:
  real chrome.exe + copied user profile + --remote-debugging-port=9222,
  then agent-browser --cdp 9222 for automation.

Why this setup (see artifacts/1688-single-item-test-20260913/real-browser-evidence/):
  - agent-browser's bundled Chrome-for-Testing gets flagged by Taobao/1688
    risk control: slider captcha never passes.
  - Real Chrome with the real profile passes the captcha (user can log in
    manually if the session expires) and keeps cookies in the copied profile.

Usage (run from any directory):
  python scripts/launch_1688_browser.py            # ensure browser + CDP port
  python scripts/launch_1688_browser.py --open     # also open the test draft page

Notes:
  - The copied profile lives at CHROME_USER_DATA_DIR below. If the 1688 login
    expires, the browser window will show the login page: log in manually in
    that visible window (captcha passes there), then re-run with --open.
  - Chrome 136+ refuses --remote-debugging-port on the default user-data-dir,
    which is why we always pass the dedicated copied dir.
  - Pages are always opened in a NEW tab (1688 pages sometimes freeze on CDP
    reload; fresh-tab-then-close avoids the stuck-tab issue).
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

CDP_PORT = 9222
CDP_URL = f"http://127.0.0.1:{CDP_PORT}/json/version"
CHROME_USER_DATA_DIR = r"C:\Users\30290\.workbuddy\chrome-1688-automation\UserData"
SOURCE_PROFILE_DIR = r"C:\Users\30290\AppData\Local\Google\Chrome\User Data"
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]
BLANK_FORM_PARAMS = ("operator=new",)

# 只带 draftId。**绝不要加 `operator=new`**：带上它时 1688 会渲染"新建商品"的空白表单，
# 即使 URL 里明明有 draftId——主图槽位全空、颜色规格为空、SKU 表结构都不一样。
# 执行器会因此以为草稿是空的，去走上传流程，等于往空白表单里写东西。
DEFAULT_DRAFT_URL = (
    "https://offer-new.1688.com/popular/publish.htm"
    "?draftId=6aa66093e4b0b49e2e8873c4"
)


def normalize_draft_url(url: str) -> str:
    """去掉会把页面变成"新建商品"空白表单的参数。

    资料里存的草稿 URL 常常是从浏览器地址栏直接抄下来的，带着 `operator=new`。
    直接用它打开会得到一个空表单，而 URL 上的 draftId 看上去一切正常——很难发现。
    """
    stripped = [p for p in BLANK_FORM_PARAMS if p in url]
    if not stripped:
        return url
    keep = [part for part in url.split("?")[1].split("&")
            if part and part not in BLANK_FORM_PARAMS] if "?" in url else []
    base = url.split("?")[0]
    rebuilt = f"{base}?{'&'.join(keep)}" if keep else base
    print(f"WARN: 已从 URL 去掉 {stripped}（否则会打开新建商品的空白表单）")
    print(f"      {url}\n   -> {rebuilt}")
    return rebuilt



AB_CMD = (r"C:\Users\30290\.workbuddy\binaries\node\versions\22.22.2\node_modules"
          r"\agent-browser\bin\agent-browser-win32-x64.exe")


def ab(*args: str) -> subprocess.CompletedProcess:
    """Run agent-browser over CDP, returning the completed process.

    Output may mix UTF-8 (node) and GBK (cmd wrapper); decode leniently.
    """
    return subprocess.run(
        [AB_CMD, "--cdp", str(CDP_PORT), *args],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )


def cdp_alive() -> bool:
    try:
        with urllib.request.urlopen(CDP_URL, timeout=3) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def find_chrome() -> str:
    for path in CHROME_CANDIDATES:
        if Path(path).exists():
            return path
    found = shutil.which("chrome") or shutil.which("chrome.exe")
    if found:
        return found
    sys.exit("ERROR: chrome.exe not found. Add its path to CHROME_CANDIDATES.")


def refresh_profile_copy() -> None:
    """Re-copy the real Chrome profile into the automation dir.

    Only safe when the user's normal Chrome is fully closed. Skipped by default
    because the automation copy already holds the 1688 login session; copying
    again would OVERWRITE that session with whatever the normal profile has.
    """
    src = Path(SOURCE_PROFILE_DIR)
    dst = Path(CHROME_USER_DATA_DIR)
    if not src.exists():
        sys.exit(f"ERROR: source profile not found: {src}")
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    print(f"profile copied -> {dst}")


def launch() -> None:
    if cdp_alive():
        print("CDP already up: http://127.0.0.1:9222 (reusing running browser)")
        return
    if not Path(CHROME_USER_DATA_DIR).exists():
        sys.exit(
            f"ERROR: automation profile missing: {CHROME_USER_DATA_DIR}\n"
            "Run with --refresh-profile while your normal Chrome is fully closed."
        )
    chrome = find_chrome()
    print(f"starting real Chrome with CDP port {CDP_PORT} ...")
    subprocess.Popen(
        [
            chrome,
            f"--remote-debugging-port={CDP_PORT}",
            f"--user-data-dir={CHROME_USER_DATA_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(30):
        if cdp_alive():
            print("CDP port is up: http://127.0.0.1:9222")
            return
        time.sleep(1)
    sys.exit("ERROR: Chrome started but CDP port never opened. Is another "
             "Chrome instance using the same user-data-dir?")


def open_draft(url: str) -> None:
    """Open the URL in a NEW tab via agent-browser over CDP."""
    ab("tab", "new")
    r = ab("open", normalize_draft_url(url))
    print((r.stdout or r.stderr or "").strip())
    ab("wait", "--load", "load")
    time.sleep(4)
    u = ab("get", "url")
    t = ab("get", "title")
    print("URL  :", u.stdout.strip())
    print("Title:", t.stdout.strip())
    if "login" in u.stdout.lower() or "login" in t.stdout.lower():
        print("WARNING: redirected to a login page - the 1688 session expired.")
        print("Log in manually in the visible Chrome window, then re-run.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--open", action="store_true",
                    help="also open the test draft page in a new tab")
    ap.add_argument("--url", default=DEFAULT_DRAFT_URL,
                    help="URL to open with --open (default: test draft)")
    ap.add_argument("--refresh-profile", action="store_true",
                    help="re-copy the normal Chrome profile (normal Chrome "
                         "must be fully closed; overwrites the stored 1688 "
                         "session in the automation copy)")
    args = ap.parse_args()

    if args.refresh_profile:
        refresh_profile_copy()
    launch()
    if args.open:
        open_draft(args.url)


if __name__ == "__main__":
    main()
