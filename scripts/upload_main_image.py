"""Push local image files into the 图片管家 picker's local-upload file input.

Flow:
  1. connect the page target that owns the 插入图片 dialog
  2. enter the picman iframe via an isolated world
  3. make sure the 我的电脑 tab is active (li.tab-upload)
  4. grab the file input as a RemoteObject and DOM.setFileInputFiles it

Usage: python upload_main_image.py <pageTargetPrefix> <framePrefix> <file> [file...]
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_client import CDP, targets  # noqa: E402

page_prefix, frame_prefix = sys.argv[1], sys.argv[2]
files = sys.argv[3:]


def frame_id_of(c, prefix):
    tree = c.send("Page.getFrameTree")
    hit = []

    def walk(f):
        if f["frame"]["id"].startswith(prefix):
            hit.append(f["frame"]["id"])
        for ch in f.get("childFrames", []) or []:
            walk(ch)

    walk(tree["frameTree"])
    return hit[0] if hit else None


t = next(x for x in targets() if x["id"].startswith(page_prefix))
c = CDP(t["webSocketDebuggerUrl"], timeout=60)
c.send("Page.enable")
c.send("DOM.enable")
c.send("Runtime.enable")

fid = frame_id_of(c, frame_prefix)
ctx = c.send("Page.createIsolatedWorld", {"frameId": fid, "worldName": "uploader"})["executionContextId"]

# 1) make sure the local-upload tab is active and the input exists
prep = c.send("Runtime.evaluate", {
    "contextId": ctx, "awaitPromise": True, "returnByValue": True,
    "expression": r"""
    (async () => {
      const findInput = () => document.querySelector('.uploader input[type=file]')
        || [...document.querySelectorAll('input[type=file]')][0];
      if (!document.querySelector('.uploader')) {
        const li = document.querySelector('li.tab-upload');
        if (li) li.click();
        await new Promise(r => setTimeout(r, 1500));
      }
      const inp = findInput();
      return { hasInput: !!inp, tabActive: !!document.querySelector('.uploader'),
               albumSelected: (document.body.innerText.match(/当前相册[：:]\s*(\S+)/) || [])[1] || null };
    })()
    """
})["result"]["value"]
print("prep:", json.dumps(prep, ensure_ascii=False))
if not prep.get("hasInput"):
    raise SystemExit("no file input in picker frame")

# 2) grab the element handle
handle = c.send("Runtime.evaluate", {
    "contextId": ctx, "returnByValue": False,
    "expression": "(document.querySelector('.uploader input[type=file]') || document.querySelector('input[type=file]'))"
})
obj_id = handle["result"]["objectId"]

# 3) shove the files in
c.send("DOM.setFileInputFiles", {"files": files, "objectId": obj_id})
print("files pushed:", files)

# 4) watch for upload result
for i in range(12):
    time.sleep(2)
    state = c.send("Runtime.evaluate", {
        "contextId": ctx, "returnByValue": True,
        "expression": r"""
        (() => {
          const text = (document.body.innerText || '').replace(/\s+/g, ' ');
          const imgs = [...document.querySelectorAll('img')]
            .filter(i => i.offsetParent && (i.src.includes('img.alicdn.com') || i.src.includes('cbu01')))
            .map(i => i.src.slice(0, 90));
          const tips = [...document.querySelectorAll('*')]
            .filter(e => e.offsetParent && e.children.length === 0
                         && /成功|失败|上传中|不能超过|格式/.test(e.textContent))
            .map(e => e.textContent.trim().slice(0, 40));
          return { imgs: imgs.slice(0, 8), tips: [...new Set(tips)].slice(0, 6) };
        })()
        """
    })["result"]["value"]
    print(f"[{(i+1)*2}s]", json.dumps(state, ensure_ascii=False)[:400])
    if state.get("imgs"):
        break

c.close()
