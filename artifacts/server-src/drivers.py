"""Browser drivers.

`OfflineBrowserDriver` is the default: it refuses every browser action, so a
default install can never touch a live shop. `CdpBrowserDriver` drives the real
Chrome the operator already has open, over the local DevTools port.

Safety properties enforced here, not in the service:

  * the driver only ever opens a URL **it builds itself**, and refuses to act when
    the page does not match what was asked for. Two modes, told apart by the
    caller, never guessed:
      - writing an existing draft (`?draftId=…`, never `operator=new`);
      - creating a new draft (`open_new_product`), which goes through 1688's own
        category-selection page and is verified by the rendered category.
    Either way it does not navigate or reload a page a human is working in — it
    only adds its own tab;
  * `save_draft` only ever clicks the element whose id is `saveDraftButton` and
    whose text is exactly 保存草稿;
  * `publish_listing` only ever clicks `#submitFormButton`, and only when its
    text still says 我要发布. Publishing is off by default and is never reached
    unless the caller turned the switch on *and* acknowledged it separately —
    both facts enter the content fingerprint.
"""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.services.listing_browser import cdp


class BrowserDriverError(RuntimeError):
    pass


class DetailUploadStuck(BrowserDriverError):
    """详情图上传队列建起来了，但一直没开始传。

    实测（2026-09-14）在**执行器新开的标签页**上遇到过：文件确实进了 `input.files`、
    队列面板也出现了 3 个「准备上传」，但选中计数永远是 0，等满两分钟都不动；
    同一张页面在已有标签页上重试则 3 秒就传完第一张。上传器多半是还没拿到相册列表
    就接了文件。所以这个状态单独成一类异常：由调用方**重开弹层**再来一次，
    而不是当成普通失败 —— 但也绝不能直接在旧弹层上再推一次文件，
    那会把同一张图排两遍。
    """


class FormFieldMissing(BrowserDriverError):
    """当前这张发布表单上没有我们要写的那个字段。

    为什么单独成一类：1688 的「现货」和「加工定制」是**两套发布表单**（2026-09-15 实测）——
    加工定制用的是「订货数量（件）/ 预计出货时间（天）」的阶梯表，没有现货那套
    「单价 / 可售数量」，件重尺的列头也不一样，还多出「是否进口」这类必填项。
    执行器照着现货的结构去找，就会找不到。

    这种事不该按"执行失败"处理：草稿没坏、别的步骤都好好的，只是这张表单没有这个字段。
    所以调用方把它记成 blocked（需要人工补，或者该换商品类型），
    而**不要**把整次运行判成失败 —— 更不要把已经写进去的步骤一起标红。
    """


class RiskControlDetected(RuntimeError):
    """页面上出现了平台的登录/风控拦截 —— 必须立刻停下，交给人。

    **刻意不继承 `BrowserDriverError`。这一条是整个设计的关键。**

    驱动里有二十多处重试与等待循环，它们捕获的正是 `BrowserDriverError`
    （`DetailUploadStuck`、`FormFieldMissing` 都继承它，那是它们该有的行为：
    前者由调用方重开弹层再试一次，后者要被抓成 blocked）。但风控**绝不能被重试**——
    风控是按频率加码的，而"点不动就再点一次"这种写法在我们代码里到处都是，
    每重试一次就更紧一分。

    不继承，它就自动穿过全部重试循环，一处都不用改。反过来如果继承了，
    就得逐个去二十多处加 `except RiskControlDetected: raise`，漏一处就是一次真撞。

    处理方式见 `service._execute`：立即中止（后续步骤一个都不跑）、
    状态记 **`NEEDS_HUMAN`**（不是 `FAILED` —— `FAILED` 会被人当成"再跑一次"）、
    **保留标签页**交给人工接管、留一张证据截图。
    对应交付报告 §3.1「验证码、登录、风控……必须暂停」与验收项 A10。
    """

    def __init__(self, kind: str, detail: str, state: dict | None = None) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.state = state or {}


# 落在这些地址上，说明平台把我们送去登录/验证页了 —— 这是"必须交人"的情形，
# 不是"选择器写错了"。
RISK_URL_HINTS = (
    "sec.1688.com", "login.taobao.com", "login.1688.com", "member/login",
    "captcha", "punish", "x5sec", "/sorry",
)
# 阿里系风控容器。**注意**：这是推测的签名（还没在真机上见过验证页），
# 所以它只用来"命中即拦"，不用来"没命中就安全"。
RISK_MARKERS = (
    "#nc_1_wrapper", ".nc-container", "#nc_1_n1z", ".baxia-dialog",
    "#baxia-dialog-content", "#J_Punish", "[class*=J_Punish]",
)
# 页面正文里的这类文案，比容器名更稳（容器名会改版，话术不那么容易改）。
RISK_TEXT_HINTS = (
    "滑动验证", "拖动滑块", "请完成验证", "安全验证", "验证一下",
    "行为异常", "访问受限", "操作过于频繁",
)

# 一次求值把需要的都拿回来：地址、命中容器、正文文案，以及**一个可疑浮层的快照**。
#
# 浮层单独说明：它**不作为触发条件**。我们自己的图片弹层就是全屏、高 z-index 的，
# 拿它当判据会稳定误报——而"永远在报警的证据等于没有证据"。它只在一个步骤
# 即将超时时被抓下来当证据，用来把上面那组猜测的签名换成确定签名。
RISK_PROBE = """
(() => {
  const norm = t => (t || '').replace(/\\s+/g, ' ');
  const href = location.href || '';
  const markers = %s.filter(sel => { try { return !!document.querySelector(sel); }
                                     catch (e) { return false; } });
  const body = norm((document.body && document.body.innerText) || '');
  const hints = %s.filter(t => body.includes(t));
  let overlay = null;
  const vw = innerWidth, vh = innerHeight;
  for (const el of document.querySelectorAll('div,iframe,section')) {
    const r = el.getBoundingClientRect();
    if (r.width < vw * 0.6 || r.height < vh * 0.4) continue;
    const cs = getComputedStyle(el);
    if (cs.position !== 'fixed' && cs.position !== 'absolute') continue;
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const z = parseInt(cs.zIndex || '0', 10) || 0;
    if (z < 1000) continue;
    overlay = {tag: el.tagName, cls: String(el.className || '').slice(0, 120), z: z,
               w: Math.round(r.width), h: Math.round(r.height),
               head: norm(el.outerHTML || '').slice(0, 400)};
    break;
  }
  return {href: href.slice(0, 240), markers: markers, hints: hints, overlay: overlay,
          title: String(document.title || '').slice(0, 80)};
})()
""" % (list(RISK_MARKERS), list(RISK_TEXT_HINTS))


class RiskWatchdog:
    """按节流观察页面，命中风控就抛 `RiskControlDetected`。

    为什么挂在这里而不是逐个循环里：驱动里有二十多处等待/重试，逐处改一定会漏。
    挂在 `wait_until` / `_wait_tolerating_navigation` / `_click_when_present`
    这三个咽喉上，所有步骤都从这儿过。

    **节流**：默认 1.5 秒最多查一次。这些循环的间隔是 0.5–1 秒，
    不节流就等于把 CDP 往返翻一倍；节流之后最坏也只是每 1.5 秒多一次。
    """

    MIN_INTERVAL = 1.5

    def __init__(self) -> None:
        self.last_checked = 0.0

    def state(self, session) -> dict:
        """读一次页面状态。**自己吞掉一切报错，并且只认 dict。**

        两条防线，各自挡一个真实场景：

        * 吞报错：导航期间 `Runtime.evaluate` 本来就可能超时，观察失败
          不该变成一次新故障；
        * 只认 dict：测试里的会话替身 `evaluate` 返回的是 `True`/`False`，
          直接 `.get()` 会在**等待条内部**抛 `AttributeError` ——
          那会被服务层当成"未预期的执行错误"，整次运行判失败。
          一个只做观察的东西，不该有能力把运行搞崩。
        """
        try:
            state = session.evaluate(RISK_PROBE)
        except Exception:  # noqa: BLE001
            return {}
        return state if isinstance(state, dict) else {}

    def inspect(self, session, *, force: bool = False) -> dict:
        """看一眼；命中就抛。返回状态供调用方当证据用。"""
        now = time.time()
        if not force and now - self.last_checked < self.MIN_INTERVAL:
            return {}
        self.last_checked = now
        state = self.state(session)
        verdict = classify_risk(state)
        if verdict is not None:
            kind, detail = verdict
            raise RiskControlDetected(kind, detail, state)
        return state


def classify_risk(state: dict) -> tuple[str, str] | None:
    """把一次页面读数判成"要不要交人"。返回 (类型, 说明) 或 None。

    只认**具体**的信号：地址、已知容器、明确话术。
    可疑浮层不算——它会误伤我们自己的图片弹层。
    """
    if not isinstance(state, dict) or not state:
        return None
    href = str(state.get("href") or "")
    lowered = href.lower()
    markers = [str(m) for m in (state.get("markers") or [])]
    hints = [str(h) for h in (state.get("hints") or [])]
    title = str(state.get("title") or "")

    login_like = any(token in lowered for token in
                     ("login.taobao.com", "login.1688.com", "member/login"))
    if login_like:
        return ("登录态失效",
                f"页面被送到登录页（{href[:120]}）。店主需要重新登录，"
                f"登录态不会由执行器代劳")
    if markers or hints:
        evidence = "、".join(markers + hints) or "（无）"
        return ("风控/验证码",
                f"页面出现风控拦截（命中：{evidence}）。这是平台在要人过验证，"
                f"不是页面结构变了")
    other = [token for token in RISK_URL_HINTS if token in lowered]
    if other:
        return ("风控/验证码",
                f"页面被送到拦截地址（命中「{other[0]}」，完整地址 {href[:120]}）")
    if "安全" in title and "验证" in title:
        return ("风控/验证码", f"页面标题是「{title}」")
    return None


TITLE_FINDER = """
[...document.querySelectorAll('input,textarea')].find(el => (el.placeholder || '').includes('产品名称'))
  || [...document.querySelectorAll('input')]
       .filter(el => el.maxLength === 60 && el.getBoundingClientRect().width > 300)[0]
"""
COLOR_FINDER = "[...document.querySelectorAll('input')].find(el => el.placeholder === '请输入或选择颜色')"
HEIGHT_FINDER = "[...document.querySelectorAll('input')].find(el => el.placeholder === '请输入高度')"
FORM_READY_PROBE = f"(() => !!(({TITLE_FINDER})))()"

# 草稿页地址。**刻意只带 draftId，不带 operator=new** —— 后者会让 1688 渲染
# "新建商品"的空白表单，即使 URL 里明明有 draftId：主图槽位全空、规格为空，
# 光看地址栏发现不了。attach 里还有一道防线，但能不产生就不产生。
DRAFT_URL = "https://offer-new.1688.com/popular/publish.htm?draftId={draft_id}"

# 新建商品的入口。注意**不带 `/popular` 前缀** —— `popular/select.htm` 会被
# 跳到淘宝的"页面无法访问"，`select.htm` 才是真的类目选择页（2026-09-15 实测）。
NEW_PRODUCT_URL = "https://offer-new.1688.com/select.htm"

# 商品类型单选。这个值不是装饰：它决定确认类目之后平台渲染**哪一套**发布表单 ——
# 现货 → `popular/publish.htm`，加工定制 → `processing/publish.htm`，两套表单的
# 必填项不一样。所以调用方必须明确指定，不能给默认值。
PRODUCT_TYPE_RADIOS = {"现货": "new_products", "加工定制": "factory_products"}

# 选择页真的渲染出来了（常用类目是可点的链接）。
NEW_PAGE_READY = "!!document.querySelector('a.recommand-cat')"

# 新建流程落地后的表单就绪判据。比通用的 FORM_READY_PROBE 更严一层：
# 除了标题输入框，还要求保存草稿按钮已经在 —— 只等标题框会在表单刚渲染一半时
# 就返回，紧接着的写入会被后一次渲染冲掉（实测：标题读回是空串，但保存照样成功）。
NEW_FORM_READY = (
    f"(() => !!(({TITLE_FINDER})) && !!document.getElementById('saveDraftButton'))()"
)


def new_type_finder(product_type: str) -> str:
    """商品类型单选的 finder。返回 label —— 点 label 才会真的切换。"""
    value = PRODUCT_TYPE_RADIOS[product_type]
    return (
        "(() => { const input = document.querySelector("
        f"'input.ant-radio-input[value=\"{value}\"]');"
        " if (!input) return null;"
        " return input.closest('label') || input.parentElement || input; })()"
    )


def new_category_finder(name: str) -> str:
    """常用类目里同名项。只做精确同名匹配 —— 模糊匹配会把「纸盒」点到
    「文旅礼品包装纸盒」上去，而类目选错是要重来的。"""
    return ("[...document.querySelectorAll('a.recommand-cat')]"
            f".find(el => (el.textContent || '').trim() === {json.dumps(name, ensure_ascii=False)})")


# 「确认类目继续完善」。它**选完类目之前是禁用的**（antd 的 disabled 属性），
# 所以这个 finder 在没选好时返回 null，配合 `_click_when_present` 的轮询就是
# "等到真的可点再点"，而不是"点一个灰按钮然后纳闷为什么没反应"。
NEW_CONFIRM_BUTTON = """
(() => {
  const btn = [...document.querySelectorAll('button')]
    .find(b => (b.textContent || '').replace(/\\s+/g, '').includes('确认类目'));
  if (!btn || btn.disabled) return null;
  return btn;
})()
"""


def category_leaf(path: str) -> str:
    """`包装 > 纸类包装容器 > 纸盒` → `纸盒`。选择页上能点的就是末级名。"""
    parts = [piece.strip() for piece in re.split(r"[>/＞]", str(path or "")) if piece.strip()]
    return parts[-1] if parts else ""


PAGE_FACTS = """
(() => {
  const text = (document.body.innerText || '');
  const draft = location.href.match(/draftId=([0-9a-zA-Z]+)/);
  const category = location.href.match(/catId=(\\d+)/);
  // 类目编号不一定留在 URL 里（保存后平台会跳转掉 catId），但类目路径始终显示在
  // 页面上，且是人工能一眼核对的东西，所以把它单独读出来用于交叉校验。
  let categoryName = null;
  const namer = document.querySelector('.module-cat-namer');
  if (namer) {
    const clone = namer.cloneNode(true);
    clone.querySelectorAll('*').forEach(el => {
      if (['修改类目', '选择类目', '更换类目'].includes((el.textContent || '').trim())) el.remove();
    });
    categoryName = (clone.textContent || '').replace(/\\s+/g, ' ').trim() || null;
  }
  return {
    url: location.href,
    draft_id: draft ? draft[1] : null,
    category_id: category ? category[1] : null,
    category_name: categoryName,
    has_publish_button: text.includes('我要发布'),
    has_save_draft: !!document.getElementById('saveDraftButton'),
    ready: document.readyState,
  };
})()
"""


# --------------------------------------------------------------- 发布按钮
#
# 实测（2026-09-14）：发布按钮是 `button#submitFormButton.submit-buttom-action`，
# 文案「同意协议条款，我要发布」，固定在页面底部。**紧挨着详情区底部**，
# 所以绝不能靠"页面上最后一个主按钮"这类相对定位去找它。
#
# 用 id 定位 + 文案复核，和 `saveDraftButton` 同一套写法：id 认按钮，
# 文案防"平台把按钮改了用途"（比如哪天这个 id 变成了别的动作）。
PUBLISH_BUTTON = "document.getElementById('submitFormButton')"

PUBLISH_GUARD = """
(() => {
  const button = document.getElementById('submitFormButton');
  if (!button) return { ok: false, reason: '未找到发布按钮（#submitFormButton）' };
  const text = (button.textContent || '').replace(/\\s+/g, '');
  if (!text.includes('我要发布')) {
    return { ok: false,
             reason: `#submitFormButton 的文案是「${text.slice(0, 24)}」，不是发布按钮，已停止` };
  }
  const rect = button.getBoundingClientRect();
  if (!rect.width || !rect.height) return { ok: false, reason: '发布按钮不可见，已停止' };
  if (button.getAttribute('disabled') !== null) return { ok: false, reason: '发布按钮是禁用状态' };
  return {
    ok: true,
    text: text.slice(0, 24),
    // 页面上已有的报错：发布之前至少要知道表单项有没有红着
    page_has_error_field: !!document.querySelector('.ant-select-status-error'),
  };
})()
"""

PUBLISH_RESULT = """
(() => {
  const text = (document.body.innerText || '').replace(/\\s+/g, ' ');
  const errors = [...new Set([...document.querySelectorAll('*')]
    .filter(el => el.children.length === 0 && el.offsetParent
      && /必填|不能为空|不满足|请选择|请填写/.test(el.textContent)
      && el.textContent.trim().length < 60)
    .map(el => el.textContent.trim()))].slice(0, 8);
  return {
    url: location.href.slice(0, 160),
    left_publish_page: !/publish\\.htm/.test(location.href),
    success_text: /发布成功|提交成功|商品已发布|发布完成/.test(text),
    still_has_button: !!document.getElementById('submitFormButton'),
    errors: errors,
  };
})()
"""


# --------------------------------------------------------------- 类目属性
#
# 属性项是 `.decorate-cat-prop[cat-prop-id="<平台编号>"]`，名称在 `.cat-prop-label`，
# 当前值在 `.next-select-values em`。写入走 Fusion 组合框的常规交互：
# 点控件 → 浮层里出现 `li.next-menu-item` → 点中目标项 → 读回确认。
# 实测（2026-09-14）验证通过：把「材质」设成 TPE，读回 `picked: ["TPE"]` 一致。
#
# 定位一律用**平台编号**而不是属性名：名字平台随时会改，编号不会。
ATTR_PROP_ID = re.compile(r"^[0-9A-Za-z_-]{1,24}$")


def attr_control(prop_id: str) -> str:
    """属性控件的查找表达式。

    `element_center` 收的是 JS 表达式（会被包一层括号求值），不是选择器字符串。
    三种形态依次退让：组合框 → 下拉 → 裸输入框。
    """
    item = f'.decorate-cat-prop[cat-prop-id="{prop_id}"]'
    return (f"document.querySelector('{item} .next-select-values')"
            f" || document.querySelector('{item} .next-select')"
            f" || document.querySelector('{item} input')")


def attr_reader(prop_id: str) -> str:
    """读属性当前值的表达式。

    读回来的值要做空白归一化再比较，免得空格差异被当成"没写进去"。
    """
    item = f'.decorate-cat-prop[cat-prop-id="{prop_id}"]'
    return f"""
(() => {{
  const node = document.querySelector('{item}');
  if (!node) return null;
  const picked = [...node.querySelectorAll('.next-select-values em')]
    .map(e => (e.textContent || '').trim()).filter(Boolean);
  const typed = [...node.querySelectorAll('input')]
    .map(i => (i.value || '').trim()).filter(Boolean);
  return (picked.length ? picked : typed).join(' / ');
}})()
"""


ATTR_OPTIONS = r"""
(() => {
  const pops = [...document.querySelectorAll(
      '.next-overlay-wrapper, .next-menu, .ant-select-dropdown')]
    .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
  const out = [];
  for (const pop of pops) {
    for (const li of pop.querySelectorAll(
        'li.next-menu-item, .next-select-menu-item, .ant-select-item-option')) {
      const r = li.getBoundingClientRect();
      if (!r.width || !r.height) continue;
      const text = (li.textContent || '').replace(/\s+/g, '');
      if (!text || text.length > 40) continue;
      out.push({ text: text,
                 x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) });
      if (out.length >= 80) return out;
    }
  }
  return out;
})()
"""


def normalise_value(text: object) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def attr_option_finder(value: str) -> str:
    """找到文本等于目标值的选项，**先滚进视口**，再返回可点击的中心坐标。

    为什么要滚：属性列表动辄几十项（实测「材质」有 30+ 项、「工艺」99 项），
    目标项往往在滚动容器之外。`getBoundingClientRect()` 照样会给你一组坐标，
    但那组坐标点在容器外面 —— 表现成"点了、什么也没发生、值没变"，
    看起来像"这个值平台不认"，其实是我在点空气。踩过一次。
    """
    return f"""
(() => {{
  const wanted = {json.dumps(value)};
  const norm = t => (t || '').replace(/\\s+/g, '');
  const pops = [...document.querySelectorAll('.next-overlay-wrapper, .next-menu')]
    .filter(el => {{ const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }});
  for (const pop of pops) {{
    for (const li of pop.querySelectorAll('li.next-menu-item, .next-select-menu-item')) {{
      if (norm(li.textContent) !== norm(wanted)) continue;
      li.scrollIntoView({{ block: 'center' }});
      const r = li.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return null;
      const inView = r.top >= 0 && r.bottom <= window.innerHeight
                  && r.left >= 0 && r.right <= window.innerWidth;
      return {{ x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
                in_view: inView, text: norm(li.textContent).slice(0, 20) }};
    }}
  }}
  return null;
}})()
"""


def safe_prop_id(raw: object) -> str | None:
    """只接受平台编号形态的字符串 —— 它会被拼进 JS 表达式，必须先卡死。"""
    value = str(raw or "").strip()
    return value if ATTR_PROP_ID.match(value) else None


def pick_option(options: list[dict], value: str) -> dict | None:
    wanted = normalise_value(value)
    for option in options:
        if normalise_value(option.get("text")) == wanted:
            return option
    return None


def column_finder(header_text: str, row_input_count: int) -> str:
    """Locate a cell input by the x position of its table header.

    1688 splits header and body into separate tables, so header order cannot be
    trusted. Matching on the header's x coordinate survives column reordering,
    and the row is identified by how many inputs it holds (price ladder = 2,
    SKU row = 3, 件重尺 row = 4).
    """
    return f"""(() => {{
  const head = [...document.querySelectorAll('th')].find(el => el.textContent.includes({header_text!r}));
  if (!head) return null;
  const columnX = head.getBoundingClientRect().x;
  const row = [...document.querySelectorAll('tr')].find(el => el.querySelectorAll('input').length === {row_input_count});
  if (!row) return null;
  let best = null, smallest = Infinity;
  for (const input of row.querySelectorAll('input')) {{
    const gap = Math.abs(input.getBoundingClientRect().x - columnX);
    if (gap < smallest) {{ smallest = gap; best = input; }}
  }}
  return best;
}})()"""


def values_equal(expected: str, actual) -> bool:
    """Compare a written value with its read-back.

    The platform normalises numbers: `22.00` comes back as `22`. Text values are
    still compared exactly, so a genuinely mangled spec still fails.
    """
    if actual is None:
        return False
    if str(actual) == str(expected):
        return True
    try:
        return Decimal(str(actual)) == Decimal(str(expected))
    except (InvalidOperation, ValueError):
        return False


# 「购买数量 → 单价」阶梯表。工业品类目（纸包装属于这里）的现货表单用它，
# 而不是消费品表单那套「单价 + 可售数量」。识别方式是列头里有「单价」——
# 同一页上还有一张「购买数量 → 发货时间」的表，用「单价」区分不会认错。
PRICE_TABLE = """
(() => [...document.querySelectorAll('table')].find(tb =>
  [...tb.querySelectorAll('th')].some(th => (th.innerText || '').trim() === '单价')))()
"""


def price_cell(row_index: int, column: int) -> str:
    """阶梯表第 row_index 行、第 column 个输入框（0=购买数量，1=单价）。"""
    return ("(() => { const tb = (" + PRICE_TABLE.strip() + "); if (!tb) return null;"
            f" const tr = tb.querySelectorAll('tbody tr')[{row_index}];"
            " if (!tr) return null;"
            f" return tr.querySelectorAll('input')[{column}] || null; }})()")


def price_row_count() -> str:
    return ("(() => { const tb = (" + PRICE_TABLE.strip() + ");"
            " return tb ? tb.querySelectorAll('tbody tr').length : 0; })()")


def price_table_present() -> str:
    """这张页面上有没有价格阶梯表。

    **必须包成 `!!(...)`**：`PRICE_TABLE` 本身求值出的是 DOM 表格元素，
    而 `evaluate` 走的是 `returnByValue`，把 DOM 节点当返回值传回去会让 CDP
    去序列化整棵 DOM，报 `Object reference chain is too long` —— 这个错听起来
    像"页面太大"，实际是"表达式写错了"，极易误判（实测就这么误判过一次）。
    """
    return f"(() => !!({PRICE_TABLE.strip()}))()"


# 加一行。**注意图标体系是混的**：价格表用的是 Fusion 的
# `i.next-icon-add`，而紧挨着的发货时间表用 antd 的 `span.anticon-plus`。
PRICE_ADD_ROW = """
(() => {
  const tb = (%s);
  if (!tb) return null;
  const scope = tb.closest('div') || tb;
  return scope.querySelector('i.next-icon-add, .next-icon-add')
      || scope.querySelector('span.anticon-plus');
})()
""" % PRICE_TABLE.strip()


def price_rows_state() -> str:
    """整张阶梯表的当前值，用于读回核对与回执。"""
    return """
(() => {
  const tb = (%s);
  if (!tb) return null;
  return [...tb.querySelectorAll('tbody tr')].map(tr =>
    [...tr.querySelectorAll('input')].map(i => i.value));
})()
""" % PRICE_TABLE.strip()


# 「购买数量 → 发货时间」表。和价格表长得几乎一样，**靠列头区分**：
# 价格表的列头有「单价」，这张有「发货时间」。同一页上两张表都在，认错就写错地方。
DELIVERY_TABLE = """
(() => [...document.querySelectorAll('table')].find(tb =>
  [...tb.querySelectorAll('th')].some(th => (th.innerText || '').includes('发货时间'))))()
"""


def delivery_table_present() -> str:
    """这里有没有发货时间表。**必须包 `!!`** —— 理由同 `price_table_present()`：
    把 DOM 节点当 `returnByValue` 的返回值传回去会报 `Object reference chain is too long`。
    """
    return f"(() => !!({DELIVERY_TABLE.strip()}))()"


def delivery_select_finder() -> str:
    """发货时间表**第 1 行**的下拉框。

    返回的是元素本身 —— 这个 finder 只给 `element_center` 用（它会包成坐标对象）。
    它内部先 `scrollIntoView`，这点很重要：这一行在页面靠下，直接取
    `getBoundingClientRect()` 会得到**负的 y**（实测 -250），点下去打在页面外面，
    表现成"下拉打不开、选项读到空"，看着像"这个控件没有选项"。
    """
    return ("(() => { const tb = (" + DELIVERY_TABLE.strip() + "); if (!tb) return null;"
            " const tr = tb.querySelectorAll('tbody tr')[0]; if (!tr) return null;"
            " return tr.querySelector('.next-select, .ant-select'); })()")


DELIVERY_CURRENT = """
(() => {
  const tb = (%s);
  if (!tb) return null;
  const tr = tb.querySelectorAll('tbody tr')[0];
  if (!tr) return null;
  const select = tr.querySelector('.next-select, .ant-select');
  return select ? (select.innerText || '').replace(/\\s+/g, '') : null;
})()
""" % DELIVERY_TABLE.strip()


class OfflineBrowserDriver:
    name = "offline"
    reason = "未启用浏览器执行器：未配置本机 Chrome 调试端口"

    def available(self) -> tuple[bool, str]:
        return False, self.reason

    def _refuse(self):
        raise BrowserDriverError(self.reason)

    def attach(self, draft_id: str) -> None:
        self._refuse()

    def open_new_product(self, product_type: str, category: str) -> None:
        self._refuse()

    def current_draft_id(self) -> str | None:
        self._refuse()

    def facts(self) -> dict[str, Any]:
        self._refuse()

    def read_title(self) -> str | None:
        self._refuse()

    def write_title(self, title: str) -> str | None:
        self._refuse()

    def main_image_slot(self) -> dict[str, Any]:
        self._refuse()

    def upload_main_image(self, path: Path) -> dict[str, Any]:
        self._refuse()

    def upload_main_images(self, paths) -> dict[str, Any]:
        self._refuse()

    def filled_main_slots(self) -> int:
        self._refuse()

    def remove_all_main_images(self) -> list[str]:
        self._refuse()

    def remove_main_image(self) -> str | None:
        self._refuse()

    def detail_image_state(self) -> dict[str, Any]:
        self._refuse()

    def upload_detail_images(self, paths, mode: str = "keep") -> dict[str, Any]:
        self._refuse()

    def reload(self) -> None:
        self._refuse()

    def write_sku(self, mapping) -> dict[str, Any]:
        self._refuse()

    def write_price_ladder(self, tiers: list) -> dict[str, Any]:
        self._refuse()

    def read_price_ladder(self) -> list | None:
        self._refuse()

    def write_delivery_time(self, value: str) -> dict[str, Any]:
        self._refuse()

    def read_delivery_time(self) -> str | None:
        self._refuse()

    def write_dimensions(self, mapping) -> dict[str, Any]:
        self._refuse()

    def read_fields(self) -> dict[str, Any]:
        self._refuse()

    def read_attribute(self, prop_id: str) -> str | None:
        self._refuse()

    def write_category_attributes(self, items) -> dict[str, Any]:
        self._refuse()

    def save_draft(self) -> dict[str, Any]:
        self._refuse()

    def publish_listing(self) -> dict[str, Any]:
        self._refuse()

    def screenshot(self, target: Path) -> bool:
        return False

    def close(self) -> None:
        return None


READ_FIELDS = """
(() => {
  const pick = thunk => { const el = thunk(); return el ? el.value : null; };
  const images = [...document.querySelectorAll('.module-picture-cover-wrapper')]
    .filter(slot => slot.querySelector('img'))
    .map(slot => (slot.querySelector('img').src || '').slice(-42));
  const skuRow = [...document.querySelectorAll('tr')]
    .find(row => row.querySelectorAll('input').length === 3);
  const dimRow = [...document.querySelectorAll('tr')]
    .find(row => row.querySelectorAll('input').length === 4);
  const titleEl = ({TITLE_FINDER});
  return {
    title: titleEl ? titleEl.value : null,
    main_image_count: images.length,
    main_images: images,
    color_spec: pick(() => [...document.querySelectorAll('input')].find(el => el.placeholder === '请输入或选择颜色')),
    height_spec: pick(() => [...document.querySelectorAll('input')].find(el => el.placeholder === '请输入高度')),
    sku_inputs: skuRow ? [...skuRow.querySelectorAll('input')].map(el => el.value) : null,
    dimension_inputs: dimRow ? [...dimRow.querySelectorAll('input')].map(el => el.value) : null,
    errors: [...new Set([...document.querySelectorAll('*')]
      .filter(el => el.children.length === 0 && el.offsetParent
        && /必填|不能为空|不满足/.test(el.textContent) && el.textContent.trim().length < 50)
      .map(el => el.textContent.trim()))],
  };
})()
""".replace("{TITLE_FINDER}", TITLE_FINDER)

# `.module-picture-cover-wrapper` 一共 12 个，但**只有前 5 个是主图槽**：
# 6 号之后是主图视频 / 商品讲解视频 / 选型视频。数主图必须限定前 5 个，
# 否则将来有人传了视频，视频缩略图会被算成主图。
MAIN_SLOT_LIMIT = 5
MAIN_SLOTS = (f"[...document.querySelectorAll('.module-picture-cover-wrapper')]"
              f".slice(0, {MAIN_SLOT_LIMIT})")

# 「添加图片」只出现在**空的主图槽**里。写死 `slot[0]` 是错的：
# 首槽已填时它只有「删除」，finder 会报"未找到页面元素"（实测踩过）。
ADD_IMAGE_SPAN = (
    f"{MAIN_SLOTS}.map(slot => [...slot.querySelectorAll('span')]"
    ".find(el => el.textContent.trim() === '添加图片')).find(Boolean)"
)

DELETE_MAIN_IMAGE = (
    f"{MAIN_SLOTS}.map(slot => [...slot.querySelectorAll('*')]"
    ".find(el => el.children.length === 0 && el.textContent.trim() === '删除'))"
    ".find(Boolean)"
)

FILLED_MAIN_SLOTS = f"{MAIN_SLOTS}.filter(slot => slot.querySelector('img')).length"

MAIN_SLOT_URLS = (
    f"{MAIN_SLOTS}.map(slot => (slot.querySelector('img') || {{}}).src || null)"
    ".filter(Boolean)"
)

FIRST_SLOT_EMPTY = (
    "(() => { const slot = document.querySelectorAll('.module-picture-cover-wrapper')[0];"
    " return !!slot && !slot.querySelector('img'); })()"
)

# 上传完成的判据放在帧内：只认平台自己写出来的结果文本，不猜。
UPLOAD_DONE_PROBE = (
    "(() => { const text = document.body ? (document.body.innerText || '') : '';"
    " return /上传成功|上传完成/.test(text); })()"
)

# 草稿页重载后，主图区可能"容器在了、里面的按钮还没渲染"。等它真的可用再动它。
FIRST_SLOT_READY = (
    "(() => { const slot = document.querySelectorAll('.module-picture-cover-wrapper')[0];"
    " if (!slot) return false;"
    " return !!slot.querySelector('img') || /添加图片/.test(slot.innerText || ''); })()"
)

# 重载完成的判据：标题输入框回来了 + 首张主图槽位可用。
#
# **刻意不要求 `readyState === 'complete'`**：1688 的发布页（industry 和 popular 都有）
# 会长期停在 'interactive'（页面挂着不会结束的长连接），拿它当门槛会把"已经能用了"
# 永久判成"还没渲染"。改成看两个真正决定"能不能动手"的元素。
RELOAD_READY = (
    "(() => {"
    f" const title = {TITLE_FINDER};"
    " if (!title) return false;"
    " const slot = document.querySelectorAll('.module-picture-cover-wrapper')[0];"
    " if (!slot) return false;"
    " return !!slot.querySelector('img') || /添加图片/.test(slot.innerText || ''); })()"
)

# --------------------------------------------------------------- 详情页图片
#
# 详情页的图片通道和主图是**同一个 picman 选择器**，只是 sceneType 换成 hexwork
# （实测 2026-09-14）。所以「等帧 → 点页签 → 推文件 → 点提交」这套可以复用，
# 区别只在三处：
#   1. 入口按钮是详情区的「插图片」（主图是槽位里的「添加图片」）；
#   2. `input[type=file]` 带 multiple，一次能推整组图；
#   3. 提交前**必须等平台把图收下并选中** —— 弹层左上角有 `要插入的图片(N/40)`
#      这个平台自己写的计数，N 到位才算传完。用它当判据，不猜提示文案。
DETAIL_PICMAN = "picman.1688.com"
# 详情页弹层独有的参数。拿它当帧的匹配条件，就不会误抓主图那个弹层 ——
# 抓错的代价是把详情长图插进主图槽位。
DETAIL_SCENE = "sceneType=hexwork"
# picman 弹层单次最多插 40 张（界面上写着 `(0/40)`），超过就分批。
DETAIL_MAX_PER_INSERT = 40

DETAIL_INSERT_BUTTON = """
(() => {
  const all = [...document.querySelectorAll('button')]
    .filter(el => (el.textContent || '').trim() === '插图片');
  if (!all.length) return null;
  // 优先取可见的那个：页面上可能存在隐藏模板里的同名按钮。
  return all.find(el => { const r = el.getBoundingClientRect();
                          return r.width > 0 && r.height > 0; }) || all[0];
})()
"""

# 详情区当前的图片情况。三个信号一起读，因为它们各有各的骗人方式：
#
#   * `.single-component-item` —— 装修编辑器预览里"一屏一块"，**插入后立刻更新**，
#     而且是唯一能实时反映插入结果的信号。这是主判据。
#   * TinyMCE 的 `getContent()` —— 服务端最终收到的详情 HTML 就是它，但它是
#     **打开抽屉那一刻的快照**：重载后要等约 4 秒才被填上（在那之前是空串），
#     插入新图之后又不会刷新。所以它只能当交叉校验，不能当主判据。
#     实测教训：只看它，会把成功的插入判成失败。
#   * `.description-editor` 里带图背景的元素 —— 早期试过的粗口径，数量不是 1:1
#     （界面上还有别的装饰图），已经不用了。
DETAIL_STATE = """
(() => {
  const eds = (window.tinymce && window.tinymce.editors) || [];
  const readHtml = ed => { try { return ed.getContent() || ''; } catch (e) { return ''; } };
  // 详情编辑器 = 内容最长的那一个（页面上可能还有别的小编辑器）。
  let editorId = null, html = '';
  for (const ed of eds) {
    const text = readHtml(ed);
    if (text.length > html.length) { editorId = ed.id; html = text; }
  }
  const host = document.querySelector('.description-editor');
  const screens = host ? host.querySelectorAll('.single-component-item').length : 0;
  const counter = (document.body.innerText || '')
    .match(/要插入的图片\\s*[（(]\\s*(\\d+)\\s*\\/\\s*(\\d+)\\s*[）)]/);
  return {
    editor_count: eds.length,
    editor_id: editorId,
    editor_image_count: (html.match(/<img\\b/gi) || []).length,
    editor_html_length: html.length,
    preview_screen_count: screens,
    detail_host_found: !!host,
    picker_counter: counter
      ? { selected: Number(counter[1]), limit: Number(counter[2]) } : null,
  };
})()
"""

# 弹层帧内的进度：平台写的选中计数 + 队列状态。全部取页面事实。
DETAIL_PICKER_PROGRESS = """
(() => {
  const text = (document.body.innerText || '').replace(/\\s+/g, ' ');
  const counter = text.match(/要插入的图片\\s*[（(]\\s*(\\d+)\\s*\\/\\s*(\\d+)\\s*[）)]/);
  return {
    selected: counter ? Number(counter[1]) : null,
    limit: counter ? Number(counter[2]) : null,
    uploading: (text.match(/正在上传/g) || []).length,
    queued: (text.match(/准备上传/g) || []).length,
    failed: (text.match(/上传失败|格式不支持|图片过大|不能超过/g) || []).slice(0, 3),
    tips: (text.match(/上传成功[^ ]{0,12}|上传失败[^ ]{0,12}/g) || []).slice(-3),
  };
})()
"""

# 上传器就绪：相册下拉已经拿到选项。
# 相册列表是异步拉的，文件推得比它早就会出现"队列建起来了但一直不传"
# （实测遇到过，见 DetailUploadStuck）。
DETAIL_UPLOADER_READY = """
(() => {
  const input = document.querySelector('.uploader input[type=file]');
  if (!input) return false;
  const select = document.querySelector('.uploader select');
  return !!select && select.options.length > 0;
})()
"""

# 主图和详情图用的是**同一个 picman 选择器**（`sceneType` 都是 hexwork），
# 计数文案也一模一样（`要插入的图片(N/M)`），所以同一个探针两边通用 ——
# 下面这个名字只是把"它不只属于详情页"这件事说清楚。
PICMAN_PROGRESS = DETAIL_PICKER_PROGRESS
PICMAN_UPLOADER_READY = DETAIL_UPLOADER_READY

# 关闭详情图弹层。**不能**用 `offsetParent !== null` 判可见 —— 弹层是 position: fixed，
# 而 fixed 元素的 offsetParent 恒为 null，用那个条件会把关闭按钮整批滤掉。
DETAIL_CLOSE_BUTTON = """
(() => {
  const cands = [...document.querySelectorAll('a,button,span,i,em')].filter(el => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const text = (el.textContent || '').trim();
    return text === '关闭' || /(^|[\\s-])close([\\s-]|$)/i.test(String(el.className || ''));
  });
  // 取最小的那个：关闭入口总是小图标，容器级元素会大得多。
  cands.sort((a, b) => {
    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
    return ra.width * ra.height - rb.width * rb.height;
  });
  const target = cands[0];
  if (!target) return false;
  target.click();
  return true;
})()
"""


class CdpBrowserDriver:
    name = "cdp"

    # 插完之后等页面把详情区图数更新出来的时长。批量插入时装修编辑器是分批渲染的，
    # 给足时间；测试里可以调小，免得"图数没涨"这种用例要等满一分钟。
    detail_settle_timeout = 60.0
    # 判断"详情内容加载完"的口径：连续读到同一个值就算稳定。
    detail_settle_reads = 3
    detail_settle_interval = 1.5

    def __init__(self, port: int, draft_id: str) -> None:
        self.port = port
        self.draft_id = draft_id
        self.session: cdp.CdpSession | None = None
        # 这一页是执行器自己开的（而不是复用人工开好的），回执里要说清楚，
        # 免得事后分不清"谁开的页"。
        self.opened_tab = False
        # 风控看门狗：挂在 wait_until / _wait_tolerating_navigation / _click_when_present
        # 三个咽喉上。命中就抛 RiskControlDetected —— 那个异常不继承 BrowserDriverError，
        # 所以会一路穿过所有重试循环，直接中止整次运行（见该异常的说明）。
        self.risk = RiskWatchdog()

    def available(self) -> tuple[bool, str]:
        try:
            version = cdp.browser_version(self.port)
        except cdp.CdpError as error:
            return False, str(error)
        return True, f"{version.get('Browser', 'Chrome')} 调试端口 {self.port} 可用"

    def attach(self, draft_id: str) -> None:
        if draft_id != self.draft_id:
            raise BrowserDriverError("请求草稿与执行器草稿不一致")

        # 优先复用已打开的合规页面（人工开的那一个最省事），拿不到就自己开。
        #
        # 原先的设计是"只依附人工已经打开的页"，好处是绝不会写错店铺；
        # 但代价是批量上架时每个商品都要人先手动开一次页，批量就没有意义了。
        # 现在改成：优先复用，没有才开自己的标签页，而且**只新增自己的页，
        # 不去动人工正在用的页**。
        candidate: cdp.CdpSession | None = None
        try:
            _target, candidate = cdp.pick_healthy_page(
                self.port, f"draftId={draft_id}", FORM_READY_PROBE,
            )
        except cdp.CdpError:
            candidate = None

        if candidate is not None:
            self.session = candidate
            self._guard_dialogs()
            facts = self.facts()
            if "operator=new" not in str(facts.get("url") or ""):
                self._assert_belongs_to_draft(facts, draft_id)
                return
            # 这个标签页被 `operator=new` 污染了。**不要因此放弃整次运行** ——
            # 人手工浏览过之后很容易留下这种页（点一次「修改类目」就会带上它）。
            # 放掉它，改用自己拼的干净地址开一个；下面那套复核照样要过。
            self.close()

        session = self._open_draft_tab(draft_id)
        self.opened_tab = True
        self.session = session
        self._guard_dialogs()
        facts = self.facts()
        self._assert_belongs_to_draft(facts, draft_id)
        # 自己拼的地址里不可能出现 operator=new（DRAFT_URL 只带 draftId），
        # 这里再核一次是为了"两条路径同一个判据"，不给未来留分叉。
        if "operator=new" in str(facts.get("url") or ""):
            self.close()
            raise BrowserDriverError(
                "新开的草稿页竟带 operator=new，地址拼装逻辑有问题，已停止"
            )

    def _assert_belongs_to_draft(self, facts: dict, draft_id: str) -> None:
        """确认这一页确实是目标草稿，而且不是被 operator=new 污染的空白表单。"""
        if facts.get("draft_id") != draft_id:
            self.close()
            raise BrowserDriverError(
                f"当前打开的草稿是 {facts.get('draft_id') or '未知'}，与目标 {draft_id} 不一致，已停止"
            )
        # `operator=new` 会让 1688 渲染"新建商品"的空白表单，**即使 URL 里带着 draftId**：
        # 主图槽位全空、规格为空，光看 URL 发现不了。这时继续执行就是往一张空白表单里写。
        if "operator=new" in str(facts.get("url") or ""):
            self.close()
            raise BrowserDriverError(
                "当前标签页带 operator=new，是「新建商品」的空白表单，不是已保存的草稿；"
                "请改用只带 draftId 的地址重新打开草稿后再执行"
            )

    def _open_draft_tab(self, draft_id: str) -> cdp.CdpSession:
        """新开一个只带 draftId 的草稿页，等表单真的渲染出来再返回。

        地址由 `DRAFT_URL` 拼、不接受调用方传 URL —— 这样 `operator=new`
        那个坑从源头上就构造不出来。

        等待判据用 `FORM_READY_PROBE`（标题输入框出现），而不是 readyState：
        `industry/publish.htm`（工业品类目的发布页）会长期停在 'interactive'，
        拿 readyState 当门槛会把"已经能用了"误判成"还没渲染"。
        """
        url = DRAFT_URL.format(draft_id=draft_id)
        try:
            target = cdp.open_tab(self.port, url)
        except cdp.CdpError as error:
            raise BrowserDriverError(f"打不开草稿页：{error}") from error
        debugger = target.get("webSocketDebuggerUrl")
        if not debugger:
            raise BrowserDriverError("新开的草稿页没有调试地址，无法接管")

        session = cdp.CdpSession(debugger, timeout=20.0)
        # 新开的页也可能在加载过程里弹原生对话框（例如会话失效时的提示），
        # 先接管，免得它把渲染器卡住。
        try:
            session.auto_accept_dialogs()
        except cdp.CdpError:
            pass
        deadline = time.time() + 75
        while time.time() < deadline:
            try:
                if session.evaluate(FORM_READY_PROBE):
                    return session
            except cdp.CdpError:
                pass  # 加载过程中会短暂报错，继续等
            time.sleep(1.0)
        session.close()
        raise BrowserDriverError("新开的草稿页 75 秒内没有渲染出表单，已放弃")

    def _page(self) -> cdp.CdpSession:
        if self.session is None:
            raise BrowserDriverError("浏览器执行器尚未连接草稿页")
        return self.session

    # ------------------------------------------------------------- 新建草稿
    def open_new_product(self, product_type: str, category: str) -> dict[str, Any]:
        """走 1688 自己的「新建商品」流程，把一张**可写的空白发布表单**打开。

        为什么不用 `operator=new` 直接拼地址：那条路上平台只回一个 `SYS_ERROR`
        错误页（实测），因为它拿不到类目。真正可用的入口是类目选择页
        `select.htm`，在那里选完商品类型和类目、点「确认类目继续完善」，
        平台才会渲染出对应类目的发布表单。

        地址由驱动自己拼、不接受调用方传 URL，和 `_open_draft_tab` 同一个原则：
        这样"执行器会打开哪些地址"是可枚举的。

        与 `attach` 的关系：`attach` 是"写一个已存在的草稿"，会把 `operator=new`
        当污染物挡掉；这里是"从零建一个草稿"，走的正是那条新建路径。两种意图由
        契约层的 `create_draft` 开关分开，驱动这里不做任何猜测。
        """
        if product_type not in PRODUCT_TYPE_RADIOS:
            raise BrowserDriverError(
                f"商品类型只能是 {'/'.join(PRODUCT_TYPE_RADIOS)}，收到的是 {product_type!r}")
        leaf = category_leaf(category)
        if not leaf:
            raise BrowserDriverError("平台类目为空，无法在类目选择页上定位")

        try:
            target = cdp.open_tab(self.port, NEW_PRODUCT_URL)
        except cdp.CdpError as error:
            raise BrowserDriverError(f"打不开「新建商品」页：{error}") from error
        debugger = target.get("webSocketDebuggerUrl")
        if not debugger:
            raise BrowserDriverError("新开的「新建商品」页没有调试地址，无法接管")
        session = cdp.CdpSession(debugger, timeout=20.0)
        self.session = session
        self.opened_tab = True
        try:
            session.auto_accept_dialogs()
        except cdp.CdpError:
            pass

        try:
            self._create_draft_on_forms(session, product_type, category, leaf)
        except BrowserDriverError:
            self.close()
            raise

        # 落地核对。新建流程的"页面对不对"不能用 draftId 判（此时还没有草稿号），
        # 只能看平台渲染出来的是不是**我们要的那个类目**的表单。
        facts = self.facts()
        url = str(facts.get("url") or "")
        page_category = str(facts.get("category_name") or "")
        if "catId=" not in url:
            self.close()
            raise BrowserDriverError(
                f"确认类目后落在了 {url[:90]}，这个地址里没有 catId，不是发布表单")
        if leaf not in re.sub(r"\s+", "", page_category):
            self.close()
            raise BrowserDriverError(
                f"确认类目后页面显示的是「{page_category or '未读到类目'}」，"
                f"与要求的「{category}」不一致，已停止")
        if facts.get("draft_id"):
            # 新建流程此刻不该有草稿号（保存那一刻平台才分配）。有的话说明这一页
            # 其实是某个已有草稿，继续写下去就是"以为在建新商品、实际在改老草稿"。
            self.close()
            raise BrowserDriverError(
                f"新建流程里出现了草稿号 {facts.get('draft_id')}，说明这一页指向已有草稿，已停止")
        return facts

    def _create_draft_on_forms(self, session: cdp.CdpSession, product_type: str,
                               category: str, leaf: str) -> None:
        if not self.wait_until(NEW_PAGE_READY, timeout=60, interval=1.0):
            raise BrowserDriverError("「新建商品」选择页没有渲染出类目列表")

        # 这一页是刚开的、在后台。后台标签页里 Input.dispatchMouseEvent 要么超时、
        # 要么事件不生效 —— 表现成"点了没反应"，而选择页上"点了没反应"和
        # "按钮还是禁用的"长得一模一样，很难分辨。所以**点之前先提到前台**。
        self._focus_page(session)

        # 商品类型：**必须用真实鼠标点**。实测用 JS 的 `el.click()` 也能让界面显示
        # "已选中"（单选圈变蓝），但 React 收不到这次变更，后面「确认类目」按钮
        # 会一直是灰的、点了毫无反应 —— 而这看起来很像"选择器写错了"。
        self._click_when_present(
            session, new_type_finder(product_type),
            f"商品类型「{product_type}」", timeout=20)
        time.sleep(1.0)

        # 类目：只点常用类目里的**同名项**。模糊匹配会把「纸盒」点到
        # 「文旅礼品包装纸盒」上，而类目选错之后整套表单的必填项都变了。
        try:
            self._click_when_present(
                session, new_category_finder(leaf), f"常用类目「{leaf}」", timeout=15)
        except BrowserDriverError as error:
            available = session.evaluate(
                "[...document.querySelectorAll('a.recommand-cat')]"
                ".map(el => (el.textContent || '').trim()).join('、')") or ""
            raise BrowserDriverError(
                f"{error}；常用类目里只有：{available}。"
                f"不在常用类目里的类目要走搜索选类目那条路，目前还没实现") from error
        time.sleep(1.0)

        # 选完类目，「确认类目继续完善」才从禁用变可点。等到它真的可点再点 ——
        # 这个 finder 在按钮禁用时返回 null，所以轮询本身就是"等它变可用"。
        #
        # 点完**必须复核它真的生效了**。实测遇到过一次：按钮已经是可点状态、坐标也对、
        # 类目也选对了，点下去却没有任何反应，页面停在选择页不动 ——
        # 表面现象是"确认类目后没有渲染出发布表单"，很容易被当成平台变慢。
        # 所以这里点 → 等 → 没进去就再点，并且每次等之前把页面提到前台
        # （在后台的标签页会被浏览器节流，React 应用渲染会慢得离谱）。
        for attempt in range(3):
            self._click_when_present(
                session, NEW_CONFIRM_BUTTON,
                "「确认类目继续完善」（它要等类目选完才可点）", timeout=30)
            for _ in range(8):
                self._focus_page(session, settle=0.2)
                if self.wait_until(NEW_FORM_READY, timeout=5, interval=1.0):
                    # 表单是边渲染边接数据的，按钮齐了不等于数据接完了，留点时间再动它。
                    time.sleep(2.0)
                    return
            if attempt < 2:
                time.sleep(1.5)
        raise BrowserDriverError(
            "点了「确认类目继续完善」但页面始终没有进入发布表单（重试 3 次）；"
            "页面可能还停在类目选择页")

    def _focus_page(self, session: cdp.CdpSession, timeout: float = 8.0,
                    settle: float = 0.8) -> None:
        """把这一页提到前台再动它。

        后台标签页里 `Input.dispatchMouseEvent` 会直接超时、或者事件不生效
        （见 `cdp.CdpSession.click`）。而"点了没反应"和"控件本来就是禁用的"
        在页面上一模一样，排查起来极费时间 —— 所以凡是**用坐标点击**的地方，
        都先提到前台。
        """
        try:
            session.send("Page.bringToFront", timeout=timeout)
            time.sleep(settle)
        except cdp.CdpError:
            pass

    def current_draft_id(self) -> str | None:
        """当前页面上的草稿编号。新建流程里，这个值是**保存那一刻**才出现的。"""
        return (self.facts() or {}).get("draft_id")

    def _guard_dialogs(self) -> None:
        """装好原生对话框的接管。

        **必须在 reload 之前**：`Page.enable` 一开，浏览器就把 `beforeunload`
        这类原生确认框交给 CDP、不再显示给用户；没人回话，渲染器就永久阻塞。
        没装这个，重载一个"有未保存改动"的草稿页会把标签页搞死 ——
        见 `cdp.CdpSession.auto_accept_dialogs` 的详细记录。
        """
        try:
            self._page().auto_accept_dialogs()
        except cdp.CdpError as error:
            raise BrowserDriverError(f"无法接管页面原生对话框：{error}") from error

    def facts(self) -> dict[str, Any]:
        return self._page().evaluate(PAGE_FACTS)

    def reload(self) -> None:
        """重新加载草稿页，回到服务端保存的那份内容。

        为什么需要：执行器必须建立在"服务端保存的状态"上，而不是上一次运行留在 DOM 里的
        状态。实测同一标签页反复操作后，图片弹层里的上传器会进入惰性状态——推文件毫无反应、
        也永远等不到"上传成功"，重载页面即可恢复。代价是这一页上未保存的手工改动会丢，
        所以它写在红线里，调用方知情。
        """
        session = self._page()
        # 重载前必须先把对话框接管装好。这一页上如果有未保存的手工改动，
        # 重载会触发 beforeunload 确认；没接管的话浏览器会把它交给 CDP 却没人回话，
        # 渲染器就此永久阻塞（实测踩过，三个标签页是这么废掉的）。
        self._guard_dialogs()
        session.send("Page.reload", {"ignoreCache": False})
        # 先确认"重载真的开始了"，再等就绪。否则紧跟着的第一轮轮询会撞上**重载前那一份
        # 还完整、还能通过判据的旧 DOM**，于是"重载完成"变成一个假信号，
        # 后面所有操作都建立在上一次运行的残留状态上。
        # 只把 readyState 离开 'complete' 当作"换了一份文档"的信号，不要求它回到 'complete'。
        #
        # 两处等待都必须容忍导航期的报错：重载会销毁执行上下文，
        # `Runtime.evaluate` 会直接超时（`Runtime.evaluate 超时（8.0s）`）。
        # 那是"正在加载"的正常表现，不是失败 —— 不容忍的话重载后第一轮就会崩。
        self._wait_tolerating_navigation("document.readyState !== 'complete'",
                                         timeout=10, interval=0.2)
        if not self._wait_tolerating_navigation(RELOAD_READY, timeout=90, interval=1.0):
            raise BrowserDriverError("重载草稿页后表单未就绪")
        time.sleep(1.5)
        settled = self.facts()
        if settled.get("draft_id") != self.draft_id:
            raise BrowserDriverError(
                f"重载后页面草稿是 {settled.get('draft_id') or '未知'}，"
                f"与目标 {self.draft_id} 不一致，已停止"
            )

    def wait_until(self, expression: str, timeout: float = 20.0, interval: float = 0.5) -> bool:
        """轮询等一个条件成立。**顺带看着风控。**

        为什么在这里看：这是所有步骤的必经之路。风控的表现就是"东西再也点不动了"，
        而如果不在这里识别，它会被报成"元素没找到 / 等超时"——
        和一次普通的选择器失效长得一模一样，于是重试、再重试，越撞越紧。

        超时前会**强制再看一眼**（绕过节流）：那正是最可疑的时刻，
        顺带把可疑浮层的快照抓进异常里当证据。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._page().evaluate(expression):
                return True
            self.risk.inspect(self._page())
            time.sleep(interval)
        self.risk.inspect(self._page(), force=True)
        return False

    def _wait_tolerating_navigation(self, expression: str, timeout: float = 20.0,
                                    interval: float = 0.5) -> bool:
        """等一个条件成立，但容忍页面导航期间的报错。

        `wait_until` 刻意不吞异常 —— 别的步骤需要立刻看到真实的报错，而不是等到超时。
        唯独重载前后不行：导航会销毁执行上下文，`Runtime.evaluate` 会超时或报错，
        那是"正在加载"的正常表现。所以这里单独放开。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self._page().evaluate(expression):
                    return True
            except cdp.CdpError:
                pass
            # 看门狗放在 try **外面**：它抛的 RiskControlDetected 不是 CdpError，
            # 本来就不会被上面吞掉，但写在里面会让下一个人以为"它会被吞"，从而
            # 放心的继续加 `except` —— 那才会真的把风控吞掉。
            self.risk.inspect(self._page())
            time.sleep(interval)
        self.risk.inspect(self._page(), force=True)
        return False

    def read_title(self) -> str | None:
        return self._page().evaluate(
            f"(() => {{ const el = ({TITLE_FINDER}); return el ? el.value : null; }})()"
        )

    def write_title(self, title: str) -> str | None:
        """把标题写进去，并**读回**。

        为什么要重试一次：刚打开的发布表单是边渲染边接数据的，标题输入框可能在
        我们打完字之后被一次重渲染**整个换掉**，打进去的内容随之消失 ——
        实测在"新建草稿"刚打开的表单上就碰到了，读回是空串。
        这种情况单看一次读回无法和"平台不认这个标题"区分，所以直接重来一次：
        重试前先等一会儿让页面稳定，重新取坐标、重新聚焦、重新打字。

        返回最终读回值，不在这里判成败 —— 判定（前缀截断 / 真不一致）归调用方，
        这一层只负责"真的打进去了"。
        """
        last: str | None = None
        for attempt in range(2):
            if attempt:
                time.sleep(1.5)
            session = self._page()
            box = cdp.element_center(session, TITLE_FINDER)
            session.click(box["x"], box["y"])
            session.type_text(title)
            session.tap_tab()
            time.sleep(0.6)
            last = self.read_title()
            if last:
                return last
        return last

    def main_image_slot(self) -> dict[str, Any]:
        return self._page().evaluate("""
(() => {
  const slot = document.querySelectorAll('.module-picture-cover-wrapper')[0];
  if (!slot) return null;
  const image = slot.querySelector('img');
  return { filled: !!image, url: image ? image.src : null,
           text: (slot.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 30) };
})()
""")

    def upload_main_images(self, paths, replace: bool = False) -> dict[str, Any]:
        """把一组本地图片填进空的主图槽。

        语义（沿用"不打扰人工挑好的图"这条既有约定）：
          * **keep（默认）**：只要草稿已经有任何一张主图，就一个字都不动，记 skipped。
            为什么不"只补空槽"：人工挑了两张、程序再补三张，出来的是一套混搭的主图，
            比缺图更难发现。所以只有"一张主图都没有"才认为这个商品还没人挑过。
          * **replace**：先删掉所有主图，再上传给定的这组（破坏性，必须显式要求）。
        """
        session = self._page()
        queue = [Path(path) for path in paths]
        if not queue:
            return {"status": "skipped", "detail": "没有可用的本地主图文件", "uploaded": 0}
        if len(queue) > MAIN_SLOT_LIMIT:
            return {
                "status": "failed", "uploaded": 0,
                "detail": f"主图最多 {MAIN_SLOT_LIMIT} 张，这次给了 {len(queue)} 张",
            }

        filled = self.filled_main_slots()
        if filled and not replace:
            return {
                "status": "skipped",
                "detail": f"草稿已有 {filled} 张主图，未改动（要替换请显式选择覆盖主图）",
                "uploaded": 0, "filled": filled,
                "url": (self.main_image_slot() or {}).get("url"),
            }
        removed: list[str] = []
        if filled:
            # 替换 = 先删干净再传。中间任何一步失败都必须停，
            # 绝不能变成"旧图没删掉、又叠了一组"。
            removed = self.remove_all_main_images()

        baseline = self.main_image_count()
        self._click_when_present(session, ADD_IMAGE_SPAN, "空主图槽的「添加图片」", timeout=30)
        if not self.wait_until("!!document.querySelector('.ui-dialog')", timeout=20):
            raise BrowserDriverError("图片选择弹层未出现")

        try:
            pushed = self._push_main_images(session, queue)
        except BrowserDriverError as error:
            # 上传失败时弹层会留在打开状态，挡住后面的步骤和下一次运行。先关掉再判。
            self._dismiss_dialog(session)
            gained = self.main_image_count() - baseline
            if gained <= 0:
                raise error
            # 实测遇到过：提示文本读不到、但图其实已经进去了。以页面事实为准，
            # 不要因为一句提示没看见就重传——重传会变成同一张图出现两次。
            result = {
                "status": "passed" if gained >= len(queue) else "warn",
                "uploaded": gained,
                "detail": (f"本地图片已上传（未读到成功提示，按页面主图数变化判定）："
                           f"进 {gained} / 预期 {len(queue)}"),
            }
        else:
            inserted = int(pushed.get("inserted") or 0)
            skipped = list(pushed.get("skipped") or [])
            # 页面事实优先：以主图槽真的多了几张为准，不信"我以为推进去了几张"。
            gained = self.main_image_count() - baseline
            names = "、".join(Path(item).name for item in skipped[:5])
            if not skipped and not pushed.get("failure"):
                result = {
                    "status": "passed",
                    "uploaded": gained,
                    "detail": f"已上传 {gained} 张主图并插入空的主图槽",
                    "url": (self.main_image_slot() or {}).get("url"),
                }
            else:
                # 有图没进去就如实说，而且**不把它变成整次运行的失败** ——
                # 已经插进去的那几张是真的写进草稿了，把整步记成 failed 会让人
                # 以为一张都没进。所以记 warn，由人决定是补图还是就这样。
                reason = pushed.get("failure") or (
                    f"平台这次最多收 {inserted} 张，剩下的没位置放")
                result = {
                    "status": "warn",
                    "uploaded": gained,
                    "detail": (f"已插入 {gained} 张主图；还有 {len(skipped)} 张没进去"
                               f"（{names}）。原因：{reason}"),
                    "skipped": skipped,
                }
        result["uploaded"] = result.get("uploaded", len(queue))
        result["removed_urls"] = removed
        result["replaced_url"] = removed[0] if removed else None
        return result

    def upload_main_image(self, path: Path, replace: bool = False) -> dict[str, Any]:
        """单张主图（旧接口，保留给已有调用方）。"""
        return self.upload_main_images([path], replace=replace)

    def filled_main_slots(self) -> int:
        return int(self._page().evaluate(FILLED_MAIN_SLOTS) or 0)

    def main_image_urls(self) -> list[str]:
        return self._page().evaluate(MAIN_SLOT_URLS) or []

    def main_image_count(self) -> int:
        """主图张数 —— **只数前 5 个槽**，6 号之后是视频位。"""
        return self.filled_main_slots()

    def remove_all_main_images(self) -> list[str]:
        """删掉草稿现有的全部主图，返回被删的 URL 列表。

        实测：点槽位里的「删除」立即生效，平台不弹二次确认。仍然保留一次确认处理——
        边界情况（例如删到只剩一张）平台可能会拦一下，不该因为多一个弹层就整步失败。
        """
        removed: list[str] = []
        for _ in range(MAIN_SLOT_LIMIT):
            url = self._remove_one_main_image()
            if url is None:
                break
            removed.append(url)
        return removed

    def remove_main_image(self) -> str | None:
        """删掉第一张主图（旧接口）。"""
        return self._remove_one_main_image()

    def _remove_one_main_image(self) -> str | None:
        """删掉当前第一张主图，返回被删的 URL。

        为什么不是简单地点一下鼠标：**槽位在删除后会重新排版**，
        "量坐标 → 派发鼠标事件"中间那一瞬元素可能已经挪走，于是点到隔壁的
        「抠白底图」上 —— 表现成"点了半天主图数不减少"，还顺手触发了一次抠图
        （实测踩过）。所以先用 JS 直接 .click()（不受排版影响），
        不生效再退回真实鼠标点击，两种都点完都读回主图数来判。
        """
        session = self._page()
        before = self.filled_main_slots()
        if not before:
            return None
        before_urls = self.main_image_urls()
        # 删除入口和"添加图片"一样，是槽位渲染完才有的。先等槽位可用。
        if not self.wait_until(FIRST_SLOT_READY, timeout=20):
            raise BrowserDriverError("主图槽位未就绪，无法删除")

        for _ in range(3):
            try:
                session.evaluate(
                    f"(() => {{ const el = {DELETE_MAIN_IMAGE};"
                    " if (!el) return false; el.click(); return true; })()")
            except cdp.CdpError:
                pass
            if self._wait_for_main_slots_below(before, timeout=6):
                self._confirm_removal_if_asked(session)
                return self._first_removed_url(before_urls)
            try:
                self._click_when_present(session, DELETE_MAIN_IMAGE, "主图槽的「删除」",
                                         timeout=8)
            except BrowserDriverError:
                time.sleep(1.0)
                continue
            self._confirm_removal_if_asked(session)
            if self._wait_for_main_slots_below(before, timeout=8):
                return self._first_removed_url(before_urls)
        raise BrowserDriverError("已点击删除，但主图数量没有减少")

    def _wait_for_main_slots_below(self, limit: int, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.filled_main_slots() < limit:
                return True
            time.sleep(0.5)
        return False

    def _first_removed_url(self, before_urls: list[str]) -> str | None:
        """删除之后重新读一遍，用差集算出到底少了哪张 —— 别拿删除前的读数量瞎猜。"""
        after = self.main_image_urls()
        gone = [url for url in before_urls if url not in after]
        return gone[0] if gone else (before_urls[0] if before_urls else None)



    def _confirm_removal_if_asked(self, session: cdp.CdpSession) -> None:
        try:
            clicked = session.evaluate("""
(() => {
  const dlg = [...document.querySelectorAll('.ui-dialog,.ui-popup,.next-dialog,[role=dialog]')]
    .find(d => d.offsetParent);
  if (!dlg) return false;
  const ok = [...dlg.querySelectorAll('a,button,span')].find(el =>
    el.children.length === 0 && ['确定', '确认', '删除'].includes((el.textContent || '').trim()));
  if (!ok) return false;
  ok.click();
  return true;
})()
""")
            if clicked:
                time.sleep(0.8)
        except cdp.CdpError:
            pass

    def _dismiss_dialog(self, session: cdp.CdpSession) -> None:
        try:
            session.evaluate("""
(() => {
  const dlg = document.querySelector('.ui-dialog');
  if (!dlg) return false;
  const closer = [...dlg.querySelectorAll('*')].find(el =>
    el.children.length === 0 && ['关闭', '取消'].includes((el.textContent || '').trim()));
  if (closer) { closer.click(); return true; }
  return false;
})()
""")
            self.wait_until("!document.querySelector('.ui-dialog')", timeout=5)
        except cdp.CdpError:
            pass

    def _push_main_images(self, session: cdp.CdpSession, paths: list[Path]) -> dict[str, Any]:
        """把一组本地文件推进主图，**按弹层自己报的上限分批**。

        分批不是优化，是这个弹层的硬约束（2026-09-15 实测）：
        主图位一共 5 个，但**同一次弹层最多只收 4 张** —— 5 个槽全空时上限也写着 4。
        推 5 张的结果是第 5 张「上传失败」，计数停在 4/4 不动，弹层看着一切正常。
        插入 4 张后弹层自动关闭，再开一次上限变成 1，第 5 张这才进得去。
        所以"一套 5 张一次推完"必然失败，而且失败信号极弱 —— 必须分批。

        `MAIN_SLOT_LIMIT`（主图位总数）用来兜住循环次数，免得平台行为变了之后死循环。
        返回 `{inserted, skipped}`：**进去了几张、哪几张没进去**，由调用方决定怎么说。
        """
        inserted = 0
        remaining = list(paths)
        rounds = 0
        failure: BrowserDriverError | None = None
        while remaining and rounds < MAIN_SLOT_LIMIT:
            rounds += 1
            try:
                pushed = self._push_main_round(session, remaining)
            except BrowserDriverError as error:
                self._dismiss_dialog(session)
                if not inserted:
                    raise
                # 前面的批次已经真的插进去了，不能因为后面一批失败就说"整体失败" ——
                # 那会让人以为一张都没进去，实际上草稿已经变了。
                failure = error
                break
            if pushed <= 0:
                break
            # 夹一下：万一哪轮返回的数字比给它的还多（平台行为变了、或者有 bug），
            # 不能让 inserted 算出一个比实际张数还大的数 —— 回执上会变成假话。
            pushed = min(int(pushed), len(remaining))
            inserted += pushed
            remaining = remaining[pushed:]
        return {
            "inserted": inserted,
            "skipped": [str(path) for path in remaining],
            "failure": str(failure) if failure else None,
            "rounds": rounds,
        }

    def _push_main_round(self, session: cdp.CdpSession, paths: list[Path]) -> int:
        """开一次弹层、推一批、插入，返回这一批真的进去了几张。

        弹层里有两层时序：容器出现 → 跨域 iframe 挂载 → 帧内应用渲染。实测还遇到过帧被替换
        （弹层被平台重开），此时沿用旧帧的上下文就是对着一个已经死掉的文档操作，表现成
        "上传成功提示一直没出现"。所以每次尝试都**重新解析帧**，
        并且只在页面事实（帧内计数）到位时才认账。
        """
        last: BrowserDriverError | None = None
        for attempt in range(2):
            try:
                return self._push_main_round_once(session, paths, attempt)
            except BrowserDriverError as error:
                last = error
                self._dismiss_dialog(session)
                time.sleep(1.5)
                if not self._reopen_picker(session):
                    break
        raise last or BrowserDriverError("主图上传未完成")

    def _reopen_picker(self, session: cdp.CdpSession) -> bool:
        """重新打开图片弹层（重试用）。打不开就说明页面不在可操作状态，直接放弃。"""
        if session.evaluate("!!document.querySelector('.ui-dialog')"):
            return True
        try:
            self._click_when_present(session, ADD_IMAGE_SPAN, "空主图槽的「添加图片」", timeout=15)
        except BrowserDriverError:
            return False
        return self.wait_until("!!document.querySelector('.ui-dialog')", timeout=20)

    def _click_when_present(self, session: cdp.CdpSession, finder: str, label: str,
                            timeout: float = 20.0) -> None:
        """等元素真的出现并渲染好，再点它。

        直接 `element_center` 会在"元素还没渲染"时抛一个裸的 CdpError（"未找到页面元素"），
        听起来像页面结构变了，实际只是没等够。所以这里统一成：轮询等待 + 明确的报错文案。
        """
        deadline = time.time() + timeout
        last: Exception | None = None
        while time.time() < deadline:
            try:
                box = cdp.element_center(session, finder)
            except cdp.CdpError as error:
                last = error
                # "点不动了"是风控最典型的表现，而且它和"选择器写错了"在页面上
                # 一模一样 —— 所以等待条本身就顺带看着风控，别等超时才去想。
                self.risk.inspect(session)
                time.sleep(0.5)
                continue
            session.click(box["x"], box["y"])
            return
        self.risk.inspect(session, force=True)
        raise BrowserDriverError(f"{label} 在 {int(timeout)} 秒内没有出现：{last}")

    def _push_main_round_once(self, session: cdp.CdpSession, paths: list[Path],
                              attempt: int) -> int:
        # 弹层容器先出现、跨域 iframe 后加载，所以必须等——只查一次会误报"未找到跨域子帧"。
        frame_id = session.wait_for_frame("picman.1688.com", timeout=30)
        if not frame_id:
            raise BrowserDriverError("图片弹层的跨域子帧加载超时，未找到上传入口")

        # 帧存在 ≠ 帧里的应用渲染完：实测帧刚出现时 readyState 还是 loading、body 是空的，
        # 大约 2 秒后才有 li.tab-upload。所以要等页签出现再点，否则会误报"未找到页签"。
        deadline = time.time() + 30
        context = session.isolated_context(frame_id, name=f"uploader{attempt}")
        while time.time() < deadline:
            context = self._fresh_context(session, frame_id, attempt) or context
            if session.evaluate("!!document.querySelector('li.tab-upload')", context_id=context):
                break
            time.sleep(0.5)
        else:
            raise BrowserDriverError("图片弹层内的上传页签加载超时")

        clicked = session.evaluate(
            "(() => { const tab = document.querySelector('li.tab-upload'); if (!tab) return false;"
            " tab.click(); return true; })()",
            context_id=context,
        )
        if not clicked:
            raise BrowserDriverError("图片弹层内未找到“我的电脑”页签")

        # 等上传器就绪（相册下拉拿到选项）再推。相册列表是异步拉的，
        # 文件推得比它早会出现"队列建起来了但一直不传"。等不到也照推，不把它变成硬失败。
        ready_deadline = time.time() + 15
        while time.time() < ready_deadline:
            if session.evaluate(PICMAN_UPLOADER_READY, context_id=context):
                break
            time.sleep(0.5)

        # **推之前先问弹层这次能收几张**。它把上限写在计数里（`要插入的图片(0/4)`），
        # 那是唯一权威的数字 —— 推得比它多，多出来的会被静默丢掉，只在队列里留一条
        # 几乎看不见的「上传失败」。读不到就退回"推全部"，由后面的计数判据兜底。
        limit = self._picker_capacity(session, context, fallback=len(paths))
        batch = paths[:limit]
        if not batch:
            return 0

        deadline = time.time() + 15
        handle = None
        while handle is None and time.time() < deadline:
            try:
                handle = cdp.element_handle(
                    session,
                    "document.querySelector('.uploader input[type=file]')"
                    " || document.querySelector('input[type=file]')",
                    context_id=context,
                )
            except cdp.CdpError:
                time.sleep(0.4)
        if handle is None:
            raise BrowserDriverError("图片弹层内未找到本地上传文件输入")

        session.send("DOM.enable")
        # 这个 input 带 multiple，一批可以一次推完（这一批不会超过弹层的上限）。
        session.set_file_input(handle, [str(path) for path in batch])

        # 判据用平台自己写的 `要插入的图片(N/M)` 计数，按张数放宽超时 ——
        # 上传是排队逐个走的。跟详情图同一套判据（同一个 picman）。
        expected = len(batch)
        deadline = time.time() + 60 + 20 * expected
        started_by = time.time() + 30
        progress: dict[str, Any] = {}
        while time.time() < deadline:
            progress = session.evaluate(PICMAN_PROGRESS, context_id=context) or {}
            selected = int(progress.get("selected") or 0)
            if expected <= selected:
                break
            if (not selected and not int(progress.get("uploading") or 0)
                    and time.time() > started_by):
                raise BrowserDriverError(
                    f"推入 {expected} 张后 30 秒内上传没有启动"
                    f"（排队 {progress.get('queued')}，失败提示 {progress.get('failed')}）")
            time.sleep(1.5)
        selected = int(progress.get("selected") or 0)
        if selected < expected:
            raise BrowserDriverError(
                f"主图未按预期被平台选中：期望 {expected} 张，弹层计数 {selected}"
                f"（上传中 {progress.get('uploading')}，排队中 {progress.get('queued')}，"
                f"失败提示 {progress.get('failed')}）")

        session.evaluate(
            "(() => { const button = document.querySelector('a.button.submit'); if (!button) return false;"
            " button.click(); return true; })()",
            context_id=context,
        )
        if not self.wait_until("!document.querySelector('.ui-dialog')", timeout=30):
            raise BrowserDriverError("图片弹层未关闭，插入可能未生效")
        time.sleep(1.5)
        return expected

    def _picker_capacity(self, session: cdp.CdpSession, context: int,
                         fallback: int) -> int:
        """问弹层：这一次最多能收几张。读不到就返回 fallback。"""
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                progress = session.evaluate(PICMAN_PROGRESS, context_id=context) or {}
            except cdp.CdpError:
                return fallback
            limit = progress.get("limit")
            if limit:
                return max(0, int(limit))
            time.sleep(0.5)
        return fallback

    def _fresh_context(self, session: cdp.CdpSession, frame_id: str, tag: str | int) -> int | None:
        """针对当前真实的弹层帧，现开一个新的隔离上下文。

        帧被平台替换时，旧上下文指向的文档已经没了：对它的查询一律返回空，
        表现成"页签找不到 / 上传完但没有提示"。每个关键步骤前重新解析一次可以避开这个坑。
        """
        latest = session.wait_for_frame("picman.1688.com", timeout=3) or frame_id
        try:
            return session.isolated_context(latest, name=f"uploader{tag}")
        except cdp.CdpError:
            return None

    # ------------------------------------------------------------- 详情页图片
    def wait_for_detail_settled(self, timeout: float = 45.0) -> dict[str, Any]:
        """等详情区的内容真的加载完，再把它当作基线。

        实测时间线（同一草稿）：重载后 2 秒时 TinyMCE 实例已经 `initialized=true`
        但 `getContent()` 是**空串**、预览里一屏都没有；4 秒时预览出现 15 屏。
        详情内容是异步加载的。在这个窗口里读基线，会得到"详情区是空的"这个**假事实**：
        keep 模式据此判定"没人插过、可以插"，于是又插了一整组出去。

        判据用"连续若干次读到同一个值"：空草稿会稳定在空（不会白等），
        有内容的草稿会从 0 跳到 N（跳变那一下不算稳定）。
        """
        reads = self.detail_settle_reads
        interval = self.detail_settle_interval
        deadline = time.time() + timeout
        history: list[int] = []
        state: dict[str, Any] = {}
        while time.time() < deadline:
            state = self.detail_image_state()
            history.append(int(state.get("image_count") or 0))
            if len(history) >= reads and len(set(history[-reads:])) == 1:
                break
            time.sleep(interval)
        return state

    def detail_image_state(self) -> dict[str, Any]:
        """详情区当前的图片情况。

        主判据是装修编辑器预览里的屏数（`.single-component-item`）—— 它是唯一
        **插入后立刻更新**的信号。TinyMCE 的图数只作交叉校验：重载后要等几秒才被填上、
        插入新图之后又完全不刷新，单看它会把成功的插入判成失败（实测踩过）。
        两个数字都进回执，事后能看出是哪个在动。
        """
        state = self._page().evaluate(DETAIL_STATE) or {}
        state["image_count"] = max(
            int(state.get("preview_screen_count") or 0),
            int(state.get("editor_image_count") or 0),
        )
        return state

    def upload_detail_images(self, paths, mode: str = "keep") -> dict[str, Any]:
        session = self._page()
        queue = [Path(path) for path in paths]
        if not queue:
            return {"status": "skipped", "detail": "没有可用的本地详情图文件", "uploaded": 0}

        # 基线必须等详情内容加载完再读：重载后编辑器先"空着"再被填上，
        # 在空的窗口里读会得出"详情区没有内容"这个假事实，keep 就会插一份重复的。
        before = self.wait_for_detail_settled()
        if before["image_count"] and mode == "keep":
            return {
                "status": "skipped",
                "detail": (f"详情区已有 {before['image_count']} 张图，未改动"
                           f"（要再追加请显式选择追加 —— 详情内容一旦叠图平台侧抹不回去）"),
                "uploaded": 0, "before": before, "after": before,
            }

        # 后台标签页里 Input.dispatchMouseEvent 会直接超时，看起来像渲染器卡死，
        # 实际只是这一页不在前台。点之前先把它提到前台。
        try:
            session.send("Page.bringToFront", timeout=8)
            time.sleep(0.8)
        except cdp.CdpError:
            pass

        chunks = [queue[index:index + DETAIL_MAX_PER_INSERT]
                  for index in range(0, len(queue), DETAIL_MAX_PER_INSERT)]
        inserted = 0
        for chunk in chunks:
            for attempt in range(2):
                try:
                    self._insert_detail_chunk(session, chunk)
                    break
                except DetailUploadStuck as error:
                    # 队列建了但一直没开始传：关掉弹层重开一次再来。
                    # **必须先关掉**：在旧弹层上再推一次文件，平台会把同一张图排两遍，
                    # 结果就是"插了 6 张而你要的是 3 张"，而且事后没人看得出来。
                    self._close_detail_picker(session)
                    if attempt:
                        raise BrowserDriverError(str(error)) from error
                    time.sleep(2.0)
                except BrowserDriverError:
                    self._close_detail_picker(session)
                    raise
            inserted += len(chunk)

        # 收尾判据必须是页面事实：详情区的图数真的涨了 inserted 张。
        # 弹层关掉 ≠ 图进去了，这一步才是"真的插进去"的证据。
        deadline = time.time() + self.detail_settle_timeout
        after = self.detail_image_state()
        while time.time() < deadline:
            after = self.detail_image_state()
            if after["image_count"] >= before["image_count"] + inserted:
                break
            time.sleep(1.5)

        gained = after["image_count"] - before["image_count"]
        shape = (f"详情区图数 {before['image_count']} → {after['image_count']}"
                 f"（预览 {after.get('preview_screen_count')} /"
                 f" TinyMCE 快照 {after.get('editor_image_count')}）")
        payload = {
            "uploaded": gained, "before": before, "after": after, "chunks": len(chunks),
        }
        # 判据是**恰好等于**，不是"不少于"：多出来一定是同一张被排了两遍，
        # 详情页会凭空多几屏，而"多出来的图"比"少几张"更难被发现。
        if gained != inserted:
            return {
                **payload, "status": "failed",
                "detail": f"请求插入 {inserted} 张，但{shape}"
                          f"，{'少' if gained < inserted else '多'} {abs(inserted - gained)} 张",
            }
        return {
            **payload, "status": "passed",
            "detail": f"已插入 {inserted} 张详情图（分 {len(chunks)} 批）；{shape}",
        }

    def _insert_detail_chunk(self, session: cdp.CdpSession, chunk: list[Path]) -> None:
        """开弹层 → 整批推文件 → 等平台把图收下并选中 → 插入。"""
        self._click_when_present(session, DETAIL_INSERT_BUTTON, "详情区的「插图片」", timeout=30)

        # 只认带 sceneType=hexwork 的帧：主图弹层是同一个 picman，抓错帧就会
        # 把详情长图插进主图槽位。宁可直接停，也不要插错地方。
        frame_id = session.wait_for_frame(DETAIL_SCENE, timeout=30)
        if not frame_id:
            if session.wait_for_frame(DETAIL_PICMAN, timeout=2):
                raise BrowserDriverError(
                    "打开的是主图图片弹层（不含 sceneType=hexwork），已停止，"
                    "避免把详情图插进主图槽位")
            raise BrowserDriverError("详情图弹层未出现")

        # 帧存在 ≠ 帧里的应用渲染完：实测帧刚出现时 body 还是空的，约 2 秒后才有页签。
        context = None
        deadline = time.time() + 30
        while time.time() < deadline:
            context = self._fresh_context(session, frame_id, "detail") or context
            if context is not None and session.evaluate(
                    "!!document.querySelector('li.tab-upload')", context_id=context):
                break
            time.sleep(0.5)
        else:
            raise BrowserDriverError("详情图弹层内的上传页签加载超时")

        session.evaluate(
            "(() => { const tab = document.querySelector('li.tab-upload');"
            " if (!tab) return false; tab.click(); return true; })()",
            context_id=context,
        )

        deadline = time.time() + 20
        handle = None
        while handle is None and time.time() < deadline:
            try:
                handle = cdp.element_handle(
                    session,
                    "document.querySelector('.uploader input[type=file]')"
                    " || document.querySelector('input[type=file]')",
                    context_id=context,
                )
            except cdp.CdpError:
                time.sleep(0.4)
        if handle is None:
            raise BrowserDriverError("详情图弹层内未找到本地上传文件输入")

        # 等上传器真的就绪再推：相册下拉拿到选项，说明它已经准备好接文件了。
        # 最多等 15 秒，等不到也照推 —— "没读到相册下拉"不该变成硬失败。
        ready_deadline = time.time() + 15
        while time.time() < ready_deadline:
            if session.evaluate(DETAIL_UPLOADER_READY, context_id=context):
                break
            time.sleep(0.5)

        session.send("DOM.enable")
        # 这个 input 带 multiple，整批一次推完（实测 3 张是排队逐个传）。
        session.set_file_input(handle, [str(path) for path in chunk])

        # 判据用平台自己写的 `要插入的图片(N/40)` 计数 —— 视觉核对过，这个 N 是"已选中"，
        # 传完平台会自动把它填进去，不需要人工勾。上传是排队逐个走的，
        # 所以超时按张数放宽，而不是给一个固定值。
        expected = len(chunk)
        deadline = time.time() + 60 + 20 * expected
        started_by = time.time() + 30
        progress: dict[str, Any] = {}
        while time.time() < deadline:
            progress = session.evaluate(DETAIL_PICKER_PROGRESS, context_id=context) or {}
            selected = int(progress.get("selected") or 0)
            if expected <= selected:
                break
            if (not selected and not int(progress.get("uploading") or 0)
                    and time.time() > started_by):
                # 半分钟里"已选"和"正在上传"都还是 0：队列建了但没跑起来。
                # 交给调用方关掉弹层重开，不要在这里硬等 —— 等到超时也只是白等。
                raise DetailUploadStuck(
                    f"推入 {expected} 张后 30 秒内上传没有启动"
                    f"（排队 {progress.get('queued')}，"
                    f"失败提示 {progress.get('failed')}）"
                )
            time.sleep(1.5)
        selected = int(progress.get("selected") or 0)
        if selected < expected:
            raise BrowserDriverError(
                f"详情图未按预期被平台选中：期望 {expected} 张，弹层计数 {selected}"
                f"（上传中 {progress.get('uploading')}，排队中 {progress.get('queued')}，"
                f"失败提示 {progress.get('failed')}）"
            )

        clicked = session.evaluate(
            "(() => { const b = document.querySelector('a.button.submit');"
            " if (!b) return false; b.click(); return true; })()",
            context_id=context,
        )
        if not clicked:
            raise BrowserDriverError("详情图弹层内未找到「插入图片」按钮")

        # 弹层关掉 = 平台接受了这次插入。
        deadline = time.time() + 90
        while time.time() < deadline:
            if not session.wait_for_frame(DETAIL_PICMAN, timeout=2):
                time.sleep(1.5)
                return
            time.sleep(1.0)
        raise BrowserDriverError("详情图弹层未关闭，插入可能未生效")

    def _close_detail_picker(self, session: cdp.CdpSession) -> bool:
        """失败收尾：关掉详情图弹层，别让它挡着页面和下一次运行。"""
        for attempt in range(3):
            if not session.wait_for_frame(DETAIL_PICMAN, timeout=2):
                return True
            try:
                if attempt == 0:
                    session.evaluate(DETAIL_CLOSE_BUTTON)
                else:
                    for kind in ("rawKeyDown", "keyUp"):
                        session.send("Input.dispatchKeyEvent", {
                            "type": kind, "key": "Escape", "code": "Escape",
                            "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27,
                        })
            except cdp.CdpError:
                pass
            time.sleep(1.5)
        return not session.wait_for_frame(DETAIL_PICMAN, timeout=2)

    def _write_element(self, finder: str, value: str, label: str) -> str:
        session = self._page()
        box = cdp.element_center(session, finder)
        session.click(box["x"], box["y"])
        session.type_text(value)
        session.tap_tab()
        time.sleep(0.8)
        readback = session.evaluate(f"(() => {{ const el = ({finder}); return el ? el.value : null; }})()")
        if not values_equal(value, readback):
            raise BrowserDriverError(f"{label}写入后读回为 {readback!r}，与 {value!r} 不一致")
        return f"{label}={value}"

    def write_sku(self, mapping) -> dict[str, Any]:
        session = self._page()
        written: list[str] = []
        unchanged: list[str] = []

        for label, finder, value in (
            ("颜色规格", COLOR_FINDER, mapping.color_spec),
            ("高度规格", HEIGHT_FINDER, mapping.height_spec),
        ):
            if not value:
                continue
            current = session.evaluate(f"(() => {{ const el = ({finder}); return el ? el.value : null; }})()")
            if current == value:
                unchanged.append(f"{label}已是 {value}")
                continue
            if current is None:
                # 这个表单上没有这个控件。不能直接去写 —— `element_center` 会抛一个
                # 裸的 CdpError，被上层当成"未预期的执行错误"，把整次运行判成失败，
                # 而实际上草稿好好的、只是这张表单没这一栏。
                raise FormFieldMissing(
                    f"这张表单上没有「{label}」这一栏（现货与加工定制的表单结构不同）")
            written.append(self._write_element(finder, value, label))
            time.sleep(0.8)

        for label, finder, value in (
            ("单价", column_finder("单价", 2), mapping.price),
            ("可售数量", column_finder("可售数量", 3), mapping.stock),
        ):
            if value is None:
                continue
            if not session.evaluate(f"(() => !!({finder}))()"):
                # 现货表单才有这两列。加工定制表单是「订货数量/预计出货时间」的阶梯表，
                # 找不到是正常的 —— 记成"这张表单没这个字段"，别当执行失败。
                raise FormFieldMissing(
                    f"这张表单上没有「{label}」这一列（现货与加工定制的表单结构不同）")
            written.append(self._write_element(finder, str(value), label))

        if not written and not unchanged:
            return {"status": "skipped", "detail": "未提供已确认的 SKU 字段值", "written": []}
        return {"status": "passed", "detail": "；".join(written + unchanged), "written": written}

    # --------------------------------------------------------- 价格阶梯（按数量）
    def write_price_ladder(self, tiers: list) -> dict[str, Any]:
        """按「购买数量 → 单价」阶梯表写价格与数量档。

        `tiers` 是 `[{quantity, price}]`，已由契约校验过（递增、不重复、两位小数）。

        实测要点（2026-09-15，纸盒 + 现货那张 industry 表单）：

          * 这张表**默认就是「按产品数量报价」模式**，不需要先去切模式；
          * 默认只有一行，点「操作」列里的 `i.next-icon-add` 加行。
            注意图标体系是混的：价格表用 Fusion 的 `next-icon-add`，
            紧挨着的发货时间表用 antd 的 `anticon-plus`；
          * 平台会把 `2.80` 归一成 `2.8` —— 比对走 `values_equal`（十进制比较），
            按字符串比会把成功的写入判成失败；
          * 这张表**没有「可售数量」那一栏**：数量和价格是绑在一起的，
            所以"填了起购数量"这件事只有写进这张表才算数。

        状态分三档，和类目属性同一套语义：全成 passed / 部分成 warn / 全没成 failed。
        """
        if not tiers:
            return {"status": "skipped", "detail": "没有提供价格阶梯", "written": []}
        session = self._page()
        try:
            session.send("Page.bringToFront", timeout=8)
            time.sleep(0.8)
        except cdp.CdpError:
            pass

        if not session.evaluate(price_table_present()):
            # 这张表单上没有价格阶梯表（比如消费品那张用「单价 + 可售数量」）。
            # 单独成一类：换调用方去走老的 SKU 写法，而不是把整次运行判成失败。
            raise FormFieldMissing("这张表单上没有「购买数量 → 单价」阶梯表")

        written: list[str] = []
        problems: list[str] = []

        current_rows = int(session.evaluate(price_row_count()) or 0)
        for _ in range(max(0, len(tiers) - current_rows)):
            try:
                box = cdp.element_center(session, PRICE_ADD_ROW)
            except cdp.CdpError:
                problems.append("找不到「加一行」按钮，阶梯只填了平台默认的那一行")
                break
            session.click(box["x"], box["y"])
            time.sleep(1.0)
            if int(session.evaluate(price_row_count()) or 0) <= current_rows:
                problems.append("点了加行但行数没变，阶梯没填全")
                break
            current_rows += 1

        for index, tier in enumerate(tiers):
            quantity = str(tier.get("quantity"))
            price = str(tier.get("price"))
            row_failed = False
            for column, value, label in ((0, quantity, "购买数量"), (1, price, "单价")):
                finder = price_cell(index, column)
                if not session.evaluate(f"(() => !!({finder}))()"):
                    problems.append(f"第 {index + 1} 档找不到「{label}」输入框")
                    row_failed = True
                    break
                try:
                    box = cdp.element_center(session, finder)
                    session.click(box["x"], box["y"])
                    session.type_text(value)
                    session.tap_tab()
                    time.sleep(0.6)
                except cdp.CdpError as error:
                    problems.append(f"第 {index + 1} 档「{label}」写不进去：{error}")
                    row_failed = True
                    break
                readback = session.evaluate(
                    f"(() => {{ const el = ({finder}); return el ? el.value : null; }})()")
                if not values_equal(value, readback):
                    problems.append(
                        f"第 {index + 1} 档「{label}」写入后读回为 {readback!r}，与 {value!r} 不一致")
                    row_failed = True
                    break
            if not row_failed:
                written.append(f"{quantity} 件 → {price}")

        status = "passed"
        if problems:
            status = "warn" if written else "failed"
        detail = "；".join(f"{item}" for item in written) if written else ""
        if problems:
            detail = (detail + "；" if detail else "") + "；".join(problems)
        return {
            "status": status,
            "detail": detail or "价格阶梯已写入",
            "written": written,
            "problems": problems,
            "readback": session.evaluate(price_rows_state()),
        }

    def read_price_ladder(self) -> list | None:
        return self._page().evaluate(price_rows_state())

    def write_delivery_time(self, value: str) -> dict[str, Any]:
        """写「买家保障发货时间」表第 1 行的发货时间。

        这一项是**发布前的硬门槛**（平台原文"第1行的发货时间为必填项"），
        而且草稿态不落库 —— 保存后重开草稿它还是空的，所以每次重跑都得填。

        两条纪律：

          * **值必须由人给。** 它是对买家的承诺，不是能从素材推导的事实；
            这个方法的入参只可能来自调用方（契约层已经用平台白名单校验过）。
          * **写之前先读页面自己的选项**。白名单是 2026-09-15 抄下来的，会过期；
            页面不会。要的值不在页面给的选项里就**不点**，如实报回来 ——
            硬点一个不存在的选项，页面上什么都不会发生，只会留下一条
            "我点过了"的假记录。
        """
        session = self._page()
        try:
            session.send("Page.bringToFront", timeout=8)
            time.sleep(0.8)
        except cdp.CdpError:
            pass

        if not session.evaluate(delivery_table_present()):
            # 用「单价 + 可售数量」那张消费品表单里没有这张表。归成"表单没这个字段"，
            # 由上层记 blocked —— 别让裸异常把整次运行判成失败。
            raise FormFieldMissing("这张表单上没有「购买数量 → 发货时间」表")

        current = session.evaluate(DELIVERY_CURRENT)
        if current and values_equal(value, current):
            return {"status": "passed", "detail": f"发货时间已是 {value}（无需改动）",
                    "written": [], "unchanged": [value]}

        # 打开下拉，读页面**此刻**给的选项。
        try:
            box = cdp.element_center(session, delivery_select_finder())
        except cdp.CdpError as error:
            raise FormFieldMissing(f"发货时间表第 1 行的下拉打不开：{error}") from error
        session.click(box["x"], box["y"])
        time.sleep(1.2)
        options = self._read_attr_options(session)
        texts = [str(item.get("text") or "") for item in options if item.get("text")]
        if texts and value not in texts:
            self._press_escape(session)
            return {
                "status": "warn",
                "detail": (f"页面上的发货时间可选值里没有 {value!r}，没有点它。"
                           f"页面此刻给的是：{' / '.join(texts[:12])}"),
                "written": [], "problems": [f"{value!r} 不在页面选项里"],
                "options": texts,
            }

        target = self._find_attr_option(session, value)
        if not target:
            self._press_escape(session)
            return {
                "status": "warn",
                "detail": f"下拉里找不到 {value!r} 这一项，没有点它",
                "written": [], "problems": [f"找不到 {value!r}"], "options": texts,
            }
        session.click(target["x"], target["y"])
        time.sleep(1.2)

        readback = session.evaluate(DELIVERY_CURRENT)
        if not values_equal(value, readback):
            return {
                "status": "warn",
                "detail": f"点了 {value!r}，但读回是 {readback!r}（可能被平台改掉了）",
                "written": [], "problems": [f"读回 {readback!r}"],
            }
        return {"status": "passed", "detail": f"发货时间={value}", "written": [value]}

    def read_delivery_time(self) -> str | None:
        return self._page().evaluate(DELIVERY_CURRENT)

    def write_dimensions(self, mapping) -> dict[str, Any]:
        session = self._page()
        dims = mapping.dimensions()
        if not dims:
            return {"status": "skipped", "detail": "未提供已确认的件重尺数值", "written": []}
        columns = (
            ("length_cm", "长(cm)", "长度"),
            ("width_cm", "宽(cm)", "宽度"),
            ("height_cm", "高(cm)", "高度"),
            ("weight_g", "重量(g)", "重量"),
        )
        written: list[str] = []
        for key, header, label in columns:
            if key not in dims:
                continue
            finder = column_finder(header, 4)
            if not session.evaluate(f"(() => !!({finder}))()"):
                raise FormFieldMissing(
                    f"这张表单上没有「{header}」这一列（现货与加工定制的表单结构不同）")
            written.append(self._write_element(finder, str(dims[key]), f"{label}({key})"))
        return {"status": "passed", "detail": "；".join(written), "written": written}

    def read_fields(self) -> dict[str, Any]:
        return self._page().evaluate(READ_FIELDS)

    # ------------------------------------------------------------- 类目属性
    def read_attribute(self, prop_id: str) -> str | None:
        return self._page().evaluate(attr_reader(prop_id))

    def write_category_attributes(self, items: list) -> dict[str, Any]:
        """按平台编号写类目属性，逐条读回核对。

        `items` 由 `category_attributes.resolve_values()` 产出，已经过"值在不在选项里"
        的校验；这里负责真正落地。**每条都读回**：写没写进去、平台有没有把它改掉，
        以页面读回为准，不以"我点过了"为准。

        状态分三档，因为"写了 5 条、1 条失败"和"一条都没写进去"是两件事：
          * 全部成功 → passed
          * 部分成功 → warn（详情里写清哪些成了、哪些没成）
          * 一条都没成 → 看原因：**页面上根本没有这些属性**记 blocked
            （换成"加工定制"表单时属性集不一样，这是模板和表单对不上，
            不是执行出了问题）；其他原因（写了但平台改了、控件写不进去）记 failed。
        """
        if not items:
            return {"status": "skipped", "detail": "没有提供类目属性值", "written": []}
        session = self._page()
        written: list[str] = []
        unchanged: list[str] = []
        problems: list[str] = []
        missing: list[str] = []

        try:
            session.send("Page.bringToFront", timeout=8)
            time.sleep(0.8)
        except cdp.CdpError:
            pass

        for item in items:
            prop_id = safe_prop_id(item.get("id"))
            name = item.get("name") or str(item.get("id"))
            value = str(item.get("value") or "").strip()
            if prop_id is None:
                problems.append(f"「{name}」的平台编号 {item.get('id')!r} 形态不对，已跳过")
                continue
            current = self.read_attribute(prop_id)
            if current is None:
                # 这条属性在这张表单上不存在。最常见的原因是模板是在另一种商品类型的
                # 表单上读的（现货 / 加工定制的属性集不一样）。
                note = f"页面上找不到「{name}」（编号 {prop_id}），这张表单可能没有这项"
                problems.append(note)
                missing.append(note)
                continue
            if normalise_value(current) == normalise_value(value):
                unchanged.append(f"{name}已是 {value}")
                continue
            try:
                self._set_attribute(session, prop_id, value)
            except BrowserDriverError as error:
                problems.append(f"{name}：{error}")
                continue
            readback = self.read_attribute(prop_id)
            if normalise_value(readback) == normalise_value(value):
                written.append(f"{name}={value}")
            else:
                problems.append(f"{name} 写入后读回为 {readback!r}，与 {value!r} 不一致")

        status = "passed"
        if problems:
            if written:
                status = "warn"
            elif missing and len(missing) == len(problems):
                # 全都没写成，而且原因全是"这张表单没这栏" —— 那是模板与表单不匹配，
                # 记 blocked 让人换对模板 / 换对商品类型，而不是判成执行失败。
                status = "blocked"
            else:
                status = "failed"
        detail = "；".join(written + unchanged + [f"未成 {item}" for item in problems]) \
            or "没有需要改动的属性"
        return {
            "status": status, "detail": detail,
            "written": written, "unchanged": unchanged, "problems": problems,
        }

    def _set_attribute(self, session: cdp.CdpSession, prop_id: str, value: str) -> None:
        """把一条属性设成目标值。找不到那个选项就报错，**绝不退化成"打了字就算"**。

        点完读回核对，不对就**重开一次再来**：下拉列表在打字过滤后会重新渲染，
        第一次点有可能被渲染盖掉（点了、值没变）。
        """
        for attempt in range(2):
            if attempt:
                # 重试前先收掉可能还开着的浮层，免得取到上一轮的坐标
                self._press_escape(session)
                time.sleep(0.8)
            box = cdp.element_center(session, attr_control(prop_id))
            session.click(box["x"], box["y"])
            time.sleep(1.0)

            target = self._find_attr_option(session, value)
            if target is None:
                # 长列表通常是懒加载/虚拟化的：把目标值打进去做过滤，再找一次
                session.type_text(value)
                time.sleep(1.2)
                target = self._find_attr_option(session, value)
            if target is None:
                # 有些组合框点一下只聚焦、不弹列表，得按一下 ↓
                self._press_arrow_down(session)
                time.sleep(1.2)
                target = self._find_attr_option(session, value)
            if target is None:
                options = self._read_attr_options(session)
                preview = "、".join(o["text"] for o in options[:6]) or "（没读到任何选项）"
                raise BrowserDriverError(f"选项里没有 {value!r}，读到的是：{preview}")
            if not target.get("in_view"):
                # 滚过之后还在视口外，那对坐标点不到东西。宁可报错也不点空气。
                raise BrowserDriverError(
                    f"{value!r} 这个选项在视口外（滚过之后仍然够不着），没有点它")

            session.click(target["x"], target["y"])
            time.sleep(1.0)
            if normalise_value(self.read_attribute(prop_id)) == normalise_value(value):
                return
        raise BrowserDriverError(
            f"点了 {value!r} 但值没有变化（重试过一次）；下拉可能在点击瞬间重渲染")

    def _find_attr_option(self, session: cdp.CdpSession, value: str) -> dict | None:
        try:
            return session.evaluate(attr_option_finder(value))
        except cdp.CdpError:
            return None

    def _press_escape(self, session: cdp.CdpSession) -> None:
        for kind in ("rawKeyDown", "keyUp"):
            session.send("Input.dispatchKeyEvent", {
                "type": kind, "key": "Escape", "code": "Escape",
                "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27,
            })

    def _read_attr_options(self, session: cdp.CdpSession) -> list[dict]:
        try:
            return session.evaluate(ATTR_OPTIONS) or []
        except cdp.CdpError:
            return []

    def _press_arrow_down(self, session: cdp.CdpSession) -> None:
        for kind in ("rawKeyDown", "keyUp"):
            session.send("Input.dispatchKeyEvent", {
                "type": kind, "key": "ArrowDown", "code": "ArrowDown",
                "windowsVirtualKeyCode": 40, "nativeVirtualKeyCode": 40,
            })

    def save_draft(self) -> dict[str, Any]:
        session = self._page()
        guard = session.evaluate("""
(() => {
  const button = document.getElementById('saveDraftButton');
  if (!button) return { ok: false, reason: '未找到保存草稿按钮' };
  if (!button.textContent.includes('保存草稿')) return { ok: false, reason: '按钮文案不是保存草稿，已停止' };
  return { ok: true, has_error_field: !!document.querySelector('.ant-select-status-error') };
})()
""")
        if not guard.get("ok"):
            raise BrowserDriverError(guard.get("reason") or "保存草稿前置检查未通过")
        box = cdp.element_center(session, "document.getElementById('saveDraftButton')")
        session.click(box["x"], box["y"])
        time.sleep(6.0)
        facts = self.facts()
        if not facts.get("draft_id"):
            raise BrowserDriverError("保存后无法确认草稿编号")
        return {
            "status": "passed",
            "detail": "已点击保存草稿（本步骤不发布）",
            "draft_id": facts["draft_id"],
            "page_has_error_field": guard.get("has_error_field"),
        }

    def publish_listing(self) -> dict[str, Any]:
        """点「同意协议条款，我要发布」。**这是本执行器里唯一不可逆的动作。**

        为什么要留这么重的守卫：写错草稿改一下就行，发布写错是客户直接看到的，
        而且牵扯类目审核与资质。所以真正点下去之前有三道检查 ——
        开关（在契约层）、按钮身份（id + 文案）、以及页面报错。

        结果判定刻意保守：**只有页面给出明确证据才算发布成功**
        （跳离发布页、或者出现"发布成功"字样）。否则记 `blocked` 让人来核对，
        绝不在没有证据的情况下把 `published` 写成 True。
        """
        session = self._page()
        guard = session.evaluate(PUBLISH_GUARD)
        if not guard.get("ok"):
            raise BrowserDriverError(guard.get("reason") or "发布前置检查未通过")

        box = cdp.element_center(session, PUBLISH_BUTTON)
        session.click(box["x"], box["y"])

        # 发布是异步的：页面会先跑一遍校验，报错就停在原地，成功就跳走。
        time.sleep(3.0)
        deadline = time.time() + 60
        observed: dict[str, Any] = {}
        while time.time() < deadline:
            observed = session.evaluate(PUBLISH_RESULT) or {}
            if observed.get("errors") or observed.get("left_publish_page") \
                    or observed.get("success_text"):
                break
            time.sleep(2.0)

        errors = [str(item) for item in (observed.get("errors") or [])]
        payload = {
            "published": False,
            "detail_url": observed.get("url"),
            "page_errors": errors,
        }
        if errors:
            return {
                **payload, "status": "failed",
                "detail": f"点击发布后平台报错：{'；'.join(errors[:3])}",
            }
        if observed.get("success_text") or observed.get("left_publish_page"):
            return {
                **payload, "published": True, "status": "passed",
                "detail": (f"平台已接受发布（{'页面提示成功' if observed.get('success_text') else '已跳离发布页'}）："
                           f"{str(observed.get('url'))[:80]}"),
            }
        # 既没报错也没证据 —— 停在原地。这种情况**不能算成功**，报出来让人核对。
        return {
            **payload, "status": "blocked",
            "detail": "已点击发布，但页面上既没有报错也没有成功证据，无法确认结果，请人工核对",
        }

    def screenshot(self, target: Path) -> bool:
        session = self._page()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)            # A background tab can be served a stale composited frame, which makes
            # two different moments produce byte-identical evidence. Bringing the
            # page to the front first is what makes the screenshot trustworthy.
            try:
                session.send("Page.bringToFront", timeout=5)
                time.sleep(0.6)
            except cdp.CdpError:
                pass
            target.write_bytes(session.screenshot())
            return True
        except (cdp.CdpError, OSError):
            return False

    def close(self) -> None:
        if self.session is not None:
            self.session.close()
            self.session = None


def build_driver(settings, draft_id: str):
    port = int(getattr(settings, "listing_browser_cdp_port", 0) or 0)
    if port <= 0:
        return OfflineBrowserDriver()
    return CdpBrowserDriver(port, draft_id)
