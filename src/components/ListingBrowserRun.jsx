import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { listingApi } from '../services/listingApi.js';
import { newId } from '../utils/uid.js';
// 粘网址时把草稿号挑出来：这一步 01 已经有了，03 复用同一份，别写两套解析。
import { parseDraftRef } from './ListingMaterialUpload.jsx';
// 展示配置表抽到 listing/config.js（阶段5），组件本体只留流程与渲染。
import { TONES, CHECKLIST_STATES, CONFIRMATION_TONES, STATUS_LABELS, OVERRIDE_FIELDS, DELIVERY_TIME_OPTIONS } from './listing/config.js';

/** 把一个字段值渲染成能读的一句话。
 *
 * 价格阶梯是对象数组，直接 `key=value` 会打出 `price_tiers=[object Object]` ——
 * 而它恰恰是纸盒这类工业品类目**真正决定价格**的那一项，最不该看不懂。
 */
// 人工清单每一项的「怎么处理」——口径来自 2026-09-13/10-09 的真机实测：
// 地址与发货时间平台在草稿态不落库；类目属性值必须在平台选项里；主图比例是硬校验。
const CHECKLIST_HOWTO = {
  send_address: '在草稿页「发货地址」下拉里选你后台已有的地址。',
  buyer_protection_delivery_time: '在「买家保障-发货时间」选一个承诺：当日发 / 24 / 48 / 72 小时… —— 这是你对买家的承诺，系统不代选。',
  category_attributes: '按页面给出的选项填（材质/工艺等）——手打的词买家按属性筛不到。',
  primary_image_ratio: '回工作台把首图裁成 1:1（边长 ≥800px）后重新上传，再跑一次预演。',
};

function mappingValue(key, value) {
  if (key === 'price_tiers' && Array.isArray(value)) {
    return value.map((tier) => `${tier.quantity} 件 → ${tier.price}`).join('；') || '（空档）';
  }
  if (value && typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function tiersFrom(rows) {
  // 只把**填完整**的档位送出去。半填的行宁可当场拦住，也不要让后端报一个
  // 让人看不懂的校验错 —— 那种错会让人以为是系统坏了。
  return rows
    .filter((row) => String(row.quantity).trim() !== '' && String(row.price).trim() !== '')
    .map((row) => ({ quantity: Number(row.quantity), price: String(row.price).trim() }));
}

function StepRow({ step }) {
  const tone = TONES[step.status] || TONES.pending;
  return (
    <li style={{ display: 'grid', gap: 2, padding: '6px 0', borderTop: '1px solid var(--border, #e5e5e5)' }}>
      <span style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
        <strong style={{ color: tone.color, minWidth: 52, fontWeight: 500 }}>{tone.label}</strong>
        <span>{step.label}</span>
      </span>
      {step.detail ? <small style={{ color: '#5f5e5a' }}>{step.detail}</small> : null}
    </li>
  );
}

export default function ListingBrowserRun({ taskId = null, onRunFinished = null }) {
  const [status, setStatus] = useState(null);
  const [taskInfo, setTaskInfo] = useState(null);
  const [plan, setPlan] = useState(null);
  const [approval, setApproval] = useState(null);
  const [receipt, setReceipt] = useState(null);
  const [title, setTitle] = useState('');
  const [overrides, setOverrides] = useState({});
  // 价格阶梯：工业品类目（纸包装属于这里）那张现货表单没有「可售数量」，
  // 它的价格是「购买数量 → 单价」表 —— 也是"1000 件起、量大价优"该填的地方。
  const [priceTiers, setPriceTiers] = useState([]);
  // 第一档是不是我们按资料预填的（只是为了让"它是从哪来的"显示得出来）。
  const [tierPrefilled, setTierPrefilled] = useState(false);
  // 发货时间：留空 = 不写（保持"由人决定"），选了才成为一步。
  const [deliveryTime, setDeliveryTime] = useState('');
  // 资料里的「发货时效」与平台选项对不上时，要说清楚为什么没预填。
  const [deliveryNote, setDeliveryNote] = useState(null);
  const [saveDraft, setSaveDraft] = useState(false);
  const [replaceMainImage, setReplaceMainImage] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  // 这次写到哪里。用户不该为了"写草稿"先去 1688 手工建一条再回来粘编号 ——
  // 只要他已经在 Chrome 里登录了 1688，"新建一条草稿"这件事执行器自己能做。
  // 资料里已经有草稿号时默认"写那一条"，否则默认"新建"。
  const [draftTarget, setDraftTarget] = useState(null);   // null = 还没定，按资料推断
  const [draftIdInput, setDraftIdInput] = useState('');
  // 新建草稿的商品类型：决定平台渲染哪一套发布表单（现货/加工定制），两套必填项不同。
  // 契约层不给默认值，这里也不替人定 —— 只是把上次的决定"现货"作为**可见**的初值，
  // 用户随时能改。发布前必须对，猜错等于整套表单都错了。
  const [productType, setProductType] = useState('现货');
  // 类目属性：{属性名: 值}。只装**填了的** —— 空值不进请求，等于"这一项不写"。
  // 平台对纸盒这类目标了 20 项**全是选填**，所以留空是合理状态，不是"没填完"。
  const [attributeValues, setAttributeValues] = useState({});
  const [attributeCatalog, setAttributeCatalog] = useState(null);  // null = 还没读到
  // 这条草稿页上**实际有**的属性。它是"该显示哪一份清单"的依据：
  // 类目模板来自"新建商品"那张表单，而写入发生在草稿页上，两边可以完全不同
  // （实测模板 20 项、草稿页 7 项，连属性名都不一样）。
  const [pageCatalog, setPageCatalog] = useState(null);
  const [pageCatalogState, setPageCatalogState] = useState('idle');  // idle|loading|error
  const [pageCatalogError, setPageCatalogError] = useState('');
  // 从页面上**点开下拉读回来的**可选值：{属性名: {options, note}}。
  // 有了它才能把控件做成真下拉；否则只能让人对着输入框猜平台认哪个词。
  const [pageOptions, setPageOptions] = useState(null);
  const [optionsState, setOptionsState] = useState('idle');  // idle|loading|error
  const [optionsError, setOptionsError] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);
  const requestId = useRef(null);

  useEffect(() => {
    let alive = true;
    listingApi.status()
      .then((data) => {
        if (!alive) return;
        setStatus(data);
        // 有资料任务时，标题与字段应当来自任务；不要用执行器的 fixture 快照去预填输入框，
        // 否则界面显示的和实际会写的可能不是一回事。
        setTitle(taskId ? '' : (data.last_run && data.last_run.plan && data.last_run.plan.title) || '');
      })
      .catch((err) => alive && setError(err.message));
    return () => {
      alive = false;
      if (timer.current) clearInterval(timer.current);
    };
  }, [taskId]);

  useEffect(() => {
    let alive = true;
    if (!taskId) {
      setTaskInfo(null);
      return undefined;
    }
    listingApi.getOfflineTask(taskId)
      .then((data) => alive && setTaskInfo(data))
      .catch((err) => alive && setError(err.message));
    return () => {
      alive = false;
    };
  }, [taskId]);

  // 资料里已经有的两件事，**不再让人抄第二遍**（同一件事实填两处，迟早对不上）：
  //
  //  * 价格阶梯：工业品类目那张现货表单没有「可售数量」这一栏，价格就是这张
  //    「购买数量 → 单价」表。资料里给了单价和起订量，就等于给了第一档 ——
  //    后端走文件夹那条链路时本来就是这么做的，界面路径以前漏了，于是接不上。
  //  * 发货时效：资料里写的是自由文本，平台要的是 11 档白名单里的一个。
  //    **只在逐字命中平台选项时**才预填；差一个字（`48小时` vs `48小时发货`）
  //    或者写着"待核实"这种占位，都留空并说明 —— 它是对买家的承诺，不猜。
  const prefilledFor = useRef(null);
  useEffect(() => {
    if (!taskInfo || prefilledFor.current === taskId) return;
    prefilledFor.current = taskId;
    // 草稿去向：资料里有草稿号就默认写那一条，没有就默认新建一条。
    // 这只是**默认**，界面上是显式的单选，人随时能改。
    const knownDraft = String(taskInfo.platform_binding?.draft_id || '').trim();
    setDraftTarget(knownDraft ? 'existing' : 'new');
    setDraftIdInput(knownDraft);
    const product = taskInfo.product || {};
    const sku = (product.skus || [])[0] || {};
    const unitPrice = typeof sku.price === 'string' ? sku.price.trim() : '';
    const minimumOrder = Number(product.minimum_order);
    const canPrefillTier = /^\d{1,9}\.\d{2}$/.test(unitPrice)
      && Number.isInteger(minimumOrder) && minimumOrder > 0;
    setPriceTiers((current) => (current.length || !canPrefillTier
      ? current
      : [{ quantity: String(minimumOrder), price: unitPrice }]));
    setTierPrefilled(canPrefillTier);
    const leadTime = String((product.logistics || {}).lead_time || '').trim();
    if (leadTime) {
      setDeliveryNote(DELIVERY_TIME_OPTIONS.includes(leadTime)
        ? { tone: 'ok', text: `已按资料里的「发货时效」预填「${leadTime}」——请核对后再决定，改掉就是你的意思。` }
        : { tone: 'warn', text: `资料里的发货时效写的是「${leadTime}」，不是平台的可选值（${DELIVERY_TIME_OPTIONS.join(' / ')}）。没有替你猜，请自己选一个。` });
      if (DELIVERY_TIME_OPTIONS.includes(leadTime)) setDeliveryTime(leadTime);
    }
  }, [taskInfo, taskId]);

  // 用 useMemo 而不是每次渲染现算：`payload` 的依赖里有它，每次现算会让
  // payload 的身份每渲染一次就变一次（回调依赖恒真），这类问题很难查。
  const tiers = useMemo(() => tiersFrom(priceTiers), [priceTiers]);
  // 有行只填了一半：这时**不发请求**。半档送出去，后端只能报一条看不出所以然的校验错。
  const tierIncomplete = priceTiers.some(
    (row) => (String(row.quantity).trim() === '') !== (String(row.price).trim() === ''),
  );

  // 资料里已经记着的草稿号（新建过一次之后，执行器会把它回填进来）。
  const knownDraftId = String(taskInfo?.platform_binding?.draft_id || '').trim();
  // 新建草稿要用的平台类目：取资料里那条**从平台查出来的**路径，
  // 不让人在这里手打（手打错一个词就是另一个类目，整套发布表单都跟着错）。
  const platformCategory = String(
    taskInfo?.platform_binding?.category_name || taskInfo?.product?.category || '').trim();
  const parsedDraft = parseDraftRef(draftIdInput);
  const effectiveDraftId = parsedDraft.draftId;
  const mode = draftTarget || (knownDraftId ? 'existing' : 'new');

  // 属性清单按**这次会用的那个类目**去读：新建时用请求给的类目，写已有草稿时用资料里的。
  const categoryForAttributes = mode === 'new'
    ? platformCategory
    : String(taskInfo?.platform_binding?.category_name || taskInfo?.product?.category || '').trim();
  // 用 useMemo：`payload` 的依赖里有它，每次渲染现算会让 payload 的身份每渲染变一次
  // （回调依赖恒真），这类问题很难查 —— 上面 tiers 也是同一个理由。
  // 界面上该显示哪一份清单：
  //   * 读到了草稿页 → 用**页面上的那几项**（这才是能填进去的），
  //     并从类目模板里借"同名项"的候选值（只是候选，写入时仍按页面核对）；
  //   * 还没读（新建草稿时也没有页面可读）→ 用类目模板，并说明它来自哪张表单。
  const activeAttributes = useMemo(() => {
    const fromPage = pageCatalog && Array.isArray(pageCatalog.attributes)
      ? pageCatalog.attributes : null;
    if (fromPage && fromPage.length) {
      const templateByName = new Map(
        (attributeCatalog?.attributes || []).map((item) => [item.name, item]),
      );
      return fromPage.map((item) => {
        const known = templateByName.get(item.name);
        const read = pageOptions && pageOptions[item.name];
        // 可选值优先级：**页面上读回来的** > 模板里同名项的 > 空。
        // 页面上读回来的才是这张表单认的值；模板那份来自另一张表单，只当兜底。
        const options = read && read.options && read.options.length
          ? read.options
          : (known?.options || []);
        return {
          name: item.name,
          required: Boolean(item.required),
          options,
          free_input: !(options.length && item.control === 'select'),
          control: item.control,
          current_on_page: item.current || '',
          options_note: read ? read.note : '',
          from_page: true,
        };
      });
    }
    return (attributeCatalog?.attributes || []).map((item) => ({ ...item, from_page: false }));
  }, [pageCatalog, pageOptions, attributeCatalog]);

  const readPageAttributes = async () => {
    setPageCatalogState('loading');
    setPageCatalogError('');
    try {
      const data = await listingApi.draftAttributes(effectiveDraftId);
      setPageCatalog(data);
      setPageCatalogState('idle');
      // 页面上没有的属性，之前填的值留着也没意义（写了会报"这张表单没这一项"）。
      const names = new Set((data.attributes || []).map((item) => item.name));
      setAttributeValues((current) => Object.fromEntries(
        Object.entries(current).filter(([name]) => names.has(name)),
      ));
    } catch (err) {
      setPageCatalogError(err.message);
      setPageCatalogState('error');
    }
  };

  const readPageOptions = async () => {
    setOptionsState('loading');
    setOptionsError('');
    try {
      const data = await listingApi.draftAttributeOptions(effectiveDraftId);
      setPageOptions(data.attributes || {});
      setOptionsState('idle');
    } catch (err) {
      setOptionsError(err.message);
      setOptionsState('error');
    }
  };

  const attributeEntries = useMemo(
    () => Object.entries(attributeValues)
      .filter(([, value]) => String(value || '').trim() !== ''),
    [attributeValues]);
  // 清单只在类目变化时读一次：它是"平台给这个类目规定了哪些属性"，与本次填了什么无关。
  const catalogFor = useRef(null);
  useEffect(() => {
    if (!categoryForAttributes) {
      setAttributeCatalog(null);
      return;
    }
    if (catalogFor.current === categoryForAttributes) return;
    catalogFor.current = categoryForAttributes;
    listingApi.categoryAttributes(categoryForAttributes)
      .then((data) => setAttributeCatalog(data))
      .catch(() => setAttributeCatalog({ found: false, attributes: [] }));
  }, [categoryForAttributes]);

  /** 写入目标这一块自己能不能过。**不发请求**，先在界面上说清楚缺什么。 */
  const draftTargetProblem = (() => {
    if (!taskId) return '';
    if (mode === 'new') {
      if (!platformCategory) {
        return '要新建草稿就得先定类目：回上面的「商品类目」选一条平台查到的路径。';
      }
      return '';
    }
    if (!effectiveDraftId) {
      return knownDraftId
        ? '草稿编号被清空了：填回来，或者改成「新建一条草稿」。'
        : '这条资料没有草稿编号。要么粘一条已有草稿的编号，要么改成「新建一条草稿」。';
    }
    return '';
  })();

  const payload = useCallback(
    () => ({
      request_id: requestId.current,
      task_id: taskId || null,
      title: title.trim() || null,
      mapping: {
        ...overrides,
        // 阶梯优先于「单价/可售数量」：数量和价格是绑在一起的，
        // "1000 件 2.80 / 5000 件 2.20" 塞不进两个标量里。
        ...(tiers.length ? { price_tiers: tiers } : {}),
        ...(deliveryTime ? { delivery_time: deliveryTime } : {}),
      },
      save_draft: saveDraft,
      main_image_mode: replaceMainImage ? 'replace' : 'keep',
      acknowledge_no_publish: acknowledged,
      // 写入目标。两种模式的安全含义正好相反，所以是**显式开关**而不是"草稿号为空
      // 就自动新建"：写已有草稿时 `operator=new` 是危险的污染，新建草稿时走的又
      // 必须是 1688 自己的「新建商品」页。契约层还会再校验一遍（新建时 draft_id
      // 必须为空、类目与商品类型必须给；非新建时不许带这两个字段）。
      ...(mode === 'new'
        ? {
          create_draft: true,
          platform_category: platformCategory || null,
          product_type: productType,
        }
        : { draft_id: effectiveDraftId || null }),
      // 只送填了的项：留空 = 这一项不写。平台对纸盒这类目标了 20 项全是选填，
      // 空着不影响保存，影响的是买家按属性筛选时能不能搜到你。
      ...(attributeEntries.length
        ? { category_attributes: Object.fromEntries(attributeEntries) }
        : {}),
    }),
    [taskId, title, overrides, tiers, deliveryTime, saveDraft, replaceMainImage,
      acknowledged, mode, platformCategory, productType, effectiveDraftId, attributeEntries],
  );

  const freshRequestId = () => {
    const id = newId();
    requestId.current = id;
    return id;
  };

  const runPlan = async () => {
    setError('');
    setBusy(true);
    setApproval(null);
    try {
      freshRequestId();
      setPlan(await listingApi.plan(payload()));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const requestApproval = async () => {
    setError('');
    setBusy(true);
    setApproval(null);
    setReceipt(null);
    try {
      freshRequestId();
      const card = await listingApi.requestExecution(payload());
      setPlan(card.plan || null);
      setApproval(card);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const decide = async (decision) => {
    if (!approval) return;
    setError('');
    setBusy(true);
    try {
      const result = await listingApi.decideConfirmation(approval.confirmation_id, decision, {
        version: approval.confirmation_version,
        idempotency_key: newId(),
      });
      setApproval({ ...approval, confirmation_version: result.version, status: result.status });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const startRun = async () => {
    setError('');
    setBusy(true);
    setReceipt(null);
    try {
      const created = await listingApi.runExecution({
        ...payload(), confirmation_id: approval.confirmation_id,
      });
      setReceipt(created);
      if (timer.current) clearInterval(timer.current);
      timer.current = setInterval(async () => {
        try {
          const latest = await listingApi.getRun(created.run_id);
          setReceipt(latest);
          if (latest.status !== 'RUNNING' && timer.current) {
            clearInterval(timer.current);
            timer.current = null;
          }
        } catch (err) {
          setError(err.message);
          if (timer.current) clearInterval(timer.current);
          timer.current = null;
        }
      }, 2000);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const evidenceBase = receipt && receipt.run_id ? listingApi.runEvidenceBase(receipt.run_id) : '';
  const approved = approval && approval.status === 'approved';
  const canRun = approved && status && status.browser_available && !busy;

  // 运行结束（成功建出新草稿、或执行过）之后把资料任务重新读一遍：
  // 执行器刚把新草稿号回填进去了，不重读的话界面上还写着"尚未执行 / 没有草稿号"，
  // 用户会以为没生效、转头又去平台手工建一条 —— 那正是这次要消掉的麻烦。
  const settledRun = receipt && receipt.status !== 'RUNNING' ? receipt.run_id : null;
  const reloadedFor = useRef(null);
  useEffect(() => {
    if (!taskId || !settledRun || reloadedFor.current === settledRun) return;
    reloadedFor.current = settledRun;
    if (!prefilledFor.current || receipt.created_draft_id) prefilledFor.current = null;
    listingApi.getOfflineTask(taskId)
      .then((data) => setTaskInfo(data))
      .catch(() => { /* 重读失败不影响回执本身，回执里已经写明草稿号 */ });
    onRunFinished?.();
  }, [taskId, settledRun, receipt, onRunFinished]);

  return (
    <section className="panel listing-execution-panel" aria-label="受控浏览器执行器">
      <div className="listing-editor-title"><span>03 / 核对与执行</span><h2>准备店铺草稿</h2></div>
      <p>
        写平台前必须先过一张人工确认单；没有发布入口。
        {taskId ? '草稿编号与字段来自所选资料任务。' : '当前未绑定资料任务，字段来自本地测试资料。'}
      </p>

      {taskId ? (
        <fieldset className="listing-draft-target" disabled={busy}
                  style={{ display: 'grid', gap: 8, marginBottom: 12 }}>
          <legend>这次写到哪里</legend>
          <small style={{ color: '#5f5e5a' }}>
            你只要在这个 Chrome 里登录了 1688，「新建一条草稿」执行器会自己做完 ——
            不用先去平台手工建一条再回来粘编号。
          </small>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input
              type="radio"
              name="listing-draft-target"
              aria-label="新建一条草稿"
              checked={mode === 'new'}
              onChange={() => setDraftTarget('new')}
            />
            新建一条草稿（保存时平台分配编号）
          </label>
          {mode === 'new' ? (
            <div style={{ display: 'grid', gap: 6, marginLeft: 24 }}>
              <span style={{ fontSize: 13 }}>
                类目：<strong>{platformCategory || '（资料里没有类目，回上面选一条）'}</strong>
                <small style={{ color: '#5f5e5a' }}>（来自资料里从平台查到的那条路径）</small>
              </span>
              <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 13 }}>
                商品类型：
                <select
                  aria-label="商品类型"
                  value={productType}
                  disabled={busy}
                  onChange={(event) => setProductType(event.target.value)}
                >
                  <option value="现货">现货</option>
                  <option value="加工定制">加工定制</option>
                </select>
                <small style={{ color: '#5f5e5a' }}>它决定平台渲染哪一套发布表单，别填错</small>
              </label>
              {knownDraftId ? (
                <span style={{ color: '#854f0b', fontSize: 13 }}>
                  注意：这条资料已经绑了草稿 {knownDraftId}。选「新建」会在店铺里<b>再多出一条</b>草稿。
                </span>
              ) : null}
            </div>
          ) : null}
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input
              type="radio"
              name="listing-draft-target"
              aria-label="写入已有草稿"
              checked={mode === 'existing'}
              onChange={() => setDraftTarget('existing')}
            />
            写入已有草稿
          </label>
          {mode === 'existing' ? (
            <label style={{ display: 'grid', gap: 4, marginLeft: 24 }}>
              草稿编号或整条网址
              <input
                aria-label="目标草稿编号"
                value={draftIdInput}
                disabled={busy}
                placeholder="6aa66093e4b0b49e2e8873c4，或直接粘整条地址"
                onChange={(event) => setDraftIdInput(event.target.value)}
              />
              {parsedDraft.wasUrl ? (
                <small style={{ color: parsedDraft.hasOperatorNew ? '#854f0b' : '#0f6e56' }}>
                  {parsedDraft.hasOperatorNew
                    ? '这条地址带 operator=new，是「修改类目」留下的空白表单页，不是能写入的草稿。'
                    : `已从地址里取出编号 ${parsedDraft.draftId}`}
                </small>
              ) : null}
            </label>
          ) : null}
          {draftTargetProblem ? (
            <span role="alert" style={{ color: '#854f0b', fontSize: 13 }}>{draftTargetProblem}</span>
          ) : (
            <small style={{ color: '#0f6e56' }}>
              保存成功后，新草稿的编号会自动记回这条资料任务，下次直接写这一条。
            </small>
          )}
        </fieldset>
      ) : null}

      {taskId && attributeCatalog ? (
        <details className="listing-attributes" style={{ marginBottom: 12 }}>
          <summary>
            类目属性（可留空）
            {activeAttributes.length
              ? ` · ${pageCatalog ? `这张草稿页有 ${activeAttributes.length} 项` : `${activeAttributes.length} 项`}`
              : ''}
            {attributeEntries.length ? ` · 已填 ${attributeEntries.length} 项` : ''}
          </summary>
          {/* 关键区别要说清楚：写已有草稿时，能填的是**那张页面上有的**，
              而不是类目模板里那张（新建商品表单）的清单。两者实测差很多。 */}
          {mode === 'existing' && effectiveDraftId ? (
            <p>
              <button type="button" disabled={busy || pageCatalogState === 'loading'}
                      onClick={readPageAttributes}>
                {pageCatalogState === 'loading'
                  ? '正在读…'
                  : (pageCatalog ? '重新读这张草稿页上的属性' : '读这张草稿页上的属性')}
              </button>
              <small style={{ color: '#5f5e5a', marginLeft: 8 }}>
                只读，不点任何控件、不改任何输入；会打开/接管一个草稿标签页，约几秒。
                读出来的是<b>这张页面上真正有的项</b> —— 类目模板是从另一张表单抄的，
                两边的属性名可能完全不同。
              </small>
              {pageCatalogError ? (
                <small style={{ display: 'block', color: '#a32d2d' }}>
                  读不到：{pageCatalogError}（下面显示的是类目模板，仅供参考）
                </small>
              ) : null}
              {pageCatalog ? (
                <small style={{ display: 'block', color: '#0f6e56' }}>
                  已按这张草稿页读到 {activeAttributes.length} 项
                  {pageCatalog.attributes.some((item) => item.current)
                    ? `，其中 ${pageCatalog.attributes.filter((item) => item.current).length} 项页面上已有值`
                    : ''}。
                </small>
              ) : null}
            </p>
          ) : null}
          {/* 读可选值要逐个点开下拉 —— 是交互、也慢，所以单独一个按钮，不自动跑。 */}
          {mode === 'existing' && effectiveDraftId ? (
            <p>
              <button type="button" disabled={busy || optionsState === 'loading'}
                      onClick={readPageOptions}>
                {optionsState === 'loading' ? '正在逐个读…' : '读可选值（会逐个点开下拉）'}
              </button>
              <small style={{ color: '#5f5e5a', marginLeft: 8 }}>
                平台对属性只认它给的词，所以先把候选读出来。这个动作**只点开、读完就收起**，
                不设置任何值；7 项大约十几秒。
              </small>
              {optionsError ? (
                <small style={{ display: 'block', color: '#a32d2d' }}>
                  读不到：{optionsError}
                </small>
              ) : null}
              {pageOptions ? (
                <small style={{ display: 'block', color: Object.values(pageOptions)
                  .some((item) => item.options.length) ? '#0f6e56' : '#854f0b' }}>
                  {Object.values(pageOptions).filter((item) => item.options.length).length
                    ? `读到 ${Object.values(pageOptions).filter((item) => item.options.length).length} 项有候选值`
                    : '这张表单上这些属性是"要打字才查"的组合框：点开不会列出全部候选。'
                      + '按平台给的词写就行，执行器会打关键字过滤并选中，写完读回核对。'}
                </small>
              ) : null}
            </p>
          ) : null}
          {!pageCatalog && attributeCatalog?.found === false ? (
            <p><small style={{ color: '#5f5e5a' }}>
              还没有「{categoryForAttributes || '这个类目'}」的属性清单 ——
              它是在真实发布页上读一次才有的。先按现在的资料跑一次，或在平台打开这个类目的
              发布页让执行器读一遍。这一项留空不影响保存。
            </small></p>
          ) : (
            <>
              <p><small style={{ color: '#5f5e5a' }}>
                {pageCatalog ? (
                  <>
                    这些是<b>这张草稿页上实际有的项</b>（不是类目模板）。买家搜索时按属性筛选 ——
                    填了更容易被搜到；平台对这类目标的全是"选填"，<b>留空不影响保存</b>。
                  </>
                ) : (
                  <>
                    这些是<b>类目模板里</b>的项（模板是从"新建商品"那张表单读的）。
                    写已有草稿时能填哪些、叫什么名字，以那一张页面为准 ——
                    先点上面的"读这张草稿页上的属性"。
                  </>
                )}
                {' '}可选值以平台为准：界面不编，写入时也会当场按页面核对。
              </small></p>
              <div style={{ display: 'grid', gap: 6 }}>
                {activeAttributes.map((item) => {
                  const value = attributeValues[item.name] || '';
                  const setValue = (next) => setAttributeValues((current) => {
                    const copy = { ...current };
                    if (next) copy[item.name] = next;
                    else delete copy[item.name];
                    return copy;
                  });
                  // 三种控件按平台给的形态走：只能选 → 下拉；能选也能写 → 输入框带候选；
                  // 平台没给选项（尺寸/自重这类）→ 纯文本。
                  if (item.options && item.options.length && !item.free_input) {
                    return (
                      <label key={item.name}
                             style={{ display: 'grid', gridTemplateColumns: '150px 1fr',
                                      gap: 8, alignItems: 'center', fontSize: 13 }}>
                        <span>{item.name}{item.required ? ' *' : ''}</span>
                        <select aria-label={`类目属性 ${item.name}`} value={value} disabled={busy}
                                onChange={(event) => setValue(event.target.value)}>
                          <option value="">（不填 — 平台标的是选填）</option>
                          {item.options.map((option) => (
                            <option key={option} value={option}>{option}</option>
                          ))}
                        </select>
                      </label>
                    );
                  }
                  return (
                    <label key={item.name}
                           style={{ display: 'grid', gridTemplateColumns: '150px 1fr',
                                    gap: 8, alignItems: 'center', fontSize: 13 }}>
                      <span>{item.name}{item.required ? ' *' : ''}</span>
                      <span style={{ display: 'grid', gap: 2 }}>
                        <input
                          aria-label={`类目属性 ${item.name}`}
                          list={`attr-${item.name}`}
                          value={value}
                          disabled={busy}
                          placeholder={item.options && item.options.length
                            ? `平台给了 ${item.options.length} 个可选值，可挑可自己写`
                            : (item.control === 'select'
                              // 页面上是下拉、但选项要打开下拉才看得到（读清单时**不点控件**，
                              // 所以这里是空的）。如实说，别假装可以随便写。
                              ? '这张页面上是下拉/组合框：值要按平台给的写，写入时会当场核对'
                              : '这一项平台没给选项，只能自己写')}
                          onChange={(event) => setValue(event.target.value)}
                        />
                        {item.options && item.options.length ? (
                          <datalist id={`attr-${item.name}`}>
                            {item.options.map((option) => (
                              <option key={option} value={option} />
                            ))}
                          </datalist>
                        ) : null}
                        {item.from_page && item.current_on_page ? (
                          <small style={{ color: '#5f5e5a' }}>
                            页面上当前是：{item.current_on_page}
                          </small>
                        ) : null}
                        {item.options_note ? (
                          <small style={{ color: '#854f0b' }}>{item.options_note}</small>
                        ) : null}
                      </span>
                    </label>
                  );
                })}
              </div>
            </>
          )}
        </details>
      ) : null}

      <details className="listing-technical-details"><summary>任务绑定与连接详情</summary>
      {taskId ? (
        <div style={{ display: 'grid', gap: 4, marginBottom: 12 }} aria-label="资料任务">
          <span>
            资料任务：<code>{taskId}</code>
            {taskInfo ? ` · 校验 ${taskInfo.validation.status} · ${taskInfo.status}` : ' · 正在读取…'}
          </span>
          {taskInfo ? (
            <>
              <span>
                草稿绑定：
                {taskInfo.platform_binding.present
                  ? `${taskInfo.platform_binding.draft_id || '无编号'} · 类目 ${taskInfo.platform_binding.category_name || taskInfo.platform_binding.category_id || '未记录'}`
                  : '资料未携带平台绑定，草稿编号需手工指定'}
              </span>
              <span>
                已确认字段：{(taskInfo.platform_binding.field_map_keys || []).join('、') || '无'}
                {taskInfo.platform_binding.carries_publish_authority
                  ? '（⚠️ 资料携带了发布授权键，应清理）'
                  : ''}
              </span>
              <span>
                执行器记录：{taskInfo.browser.run_count} 次
                {taskInfo.browser.latest ? ` · 最近 ${taskInfo.browser.latest.status}` : ''}
                {taskInfo.browser_executed ? ' · 已真实执行过' : ''}
              </span>
              {taskInfo.validation.status !== 'VALID' ? (
                <span style={{ color: '#854f0b' }}>
                  资料校验未通过，先修资料：{(taskInfo.validation.issues || []).join('；')}
                </span>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}

      {status ? (
        <div style={{ display: 'grid', gap: 4, marginBottom: 12 }}>
          <span>
            执行器：<strong>{status.driver}</strong> · {status.browser_message}
          </span>
          {taskId ? (
            <span>调试端口：{status.cdp_port} · 资料来源：上方资料任务</span>
          ) : (
            <span>
              调试端口：{status.cdp_port} · 草稿：{status.draft_id || '未识别'} · 类目：
              {status.category_name || status.category_id || '未识别'}
            </span>
          )}
          <span>资料原图校验：{status.material_verified ? '通过' : '未通过'}</span>
          {status.snapshot_issues && status.snapshot_issues.length ? (
            <span style={{ color: '#854f0b' }}>资料问题：{status.snapshot_issues.join('；')}</span>
          ) : null}
          <details>
            <summary>红线</summary>
            <ul>
              {Object.entries(status.red_lines || {}).map(([key, text]) => (
                <li key={key}>{text}</li>
              ))}
            </ul>
          </details>
        </div>
      ) : null}

      </details>
      {error ? <p role="alert" style={{ color: '#a32d2d' }}>{error}</p> : null}

      <label style={{ display: 'grid', gap: 8, marginBottom: 12 }}>
        标题（留空则用资料里的标题）
        <input
          aria-label="受控执行标题"
          maxLength={60}
          value={title}
          disabled={busy}
          onChange={(event) => setTitle(event.target.value)}
        />
      </label>

      <fieldset style={{ display: 'grid', gap: 8, marginBottom: 12 }} disabled={busy}>
        <legend>本次要覆盖的字段（留空即采用资料值，两边都没有就不写，不会猜测）</legend>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 8 }}>
          {OVERRIDE_FIELDS.map(([key, label, type]) => (
            <label key={key} style={{ display: 'grid', gap: 4 }}>
              {label}
              <input
                aria-label={label}
                type={type}
                value={overrides[key] ?? ''}
                onChange={(event) => {
                  const raw = event.target.value;
                  setOverrides((current) => {
                    const next = { ...current };
                    if (raw === '') delete next[key];
                    else next[key] = type === 'number' ? Number(raw) : raw;
                    return next;
                  });
                }}
              />
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset style={{ display: 'grid', gap: 8, marginBottom: 12 }} disabled={busy}>
        <legend>价格阶梯（按购买数量分档报价，可留空）</legend>
        <small style={{ color: '#5f5e5a' }}>
          纸包装这类工业品类目的现货表单没有「可售数量」这一栏，价格就是这张表 ——
          <b>不填这里，价格就写不进去，只能人工补。</b>
          「1000 件起、量大有优惠」填在这里。档位数量要递增，单价写两位小数（如 2.80）。
          填了就以此为准，上面的「单价」不再单独用。
        </small>
        {priceTiers.length && tierPrefilled ? (
          <small style={{ color: '#0f6e56' }}>
            第一档是按资料里的「起订量 + 单价」预填的（这份资料自己是这么记的）。
            改成你要的样子，或直接删掉。
          </small>
        ) : null}
        {priceTiers.map((row, index) => (
          <div key={index} style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <label style={{ display: 'grid', gap: 4 }}>
              购买数量
              <input
                aria-label={`阶梯 ${index + 1} 购买数量`}
                type="number"
                min="1"
                placeholder="1000"
                value={row.quantity}
                onChange={(event) => setPriceTiers((rows) => rows.map(
                  (item, at) => (at === index ? { ...item, quantity: event.target.value } : item)))}
              />
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              单价
              <input
                aria-label={`阶梯 ${index + 1} 单价`}
                placeholder="2.80"
                value={row.price}
                onChange={(event) => setPriceTiers((rows) => rows.map(
                  (item, at) => (at === index ? { ...item, price: event.target.value } : item)))}
              />
            </label>
            <button
              className="secondary-button"
              aria-label={`删掉阶梯 ${index + 1}`}
              onClick={() => setPriceTiers((rows) => rows.filter((_, at) => at !== index))}
            >
              删掉这一档
            </button>
          </div>
        ))}
        {priceTiers.length < 10 ? (
          <button
            className="secondary-button"
            onClick={() => setPriceTiers((rows) => [...rows, { quantity: '', price: '' }])}
          >
            加一档
          </button>
        ) : null}
        {tierIncomplete ? (
          <span style={{ color: '#854f0b', fontSize: 13 }}>
            有一档只填了一半。请把数量和单价都填上，或者删掉那一档 ——
            半档不会被执行。
          </span>
        ) : null}
      </fieldset>

      <label style={{ display: 'grid', gap: 4, marginBottom: 12, maxWidth: 320 }}>
        买家保障发货时间（留空即不写）
        <select
          aria-label="买家保障发货时间"
          value={deliveryTime}
          disabled={busy}
          onChange={(event) => setDeliveryTime(event.target.value)}
        >
          <option value="">（不写，需要时人工补）</option>
          {DELIVERY_TIME_OPTIONS.map((option) => (
            <option key={option} value={option}>{option}</option>
          ))}
        </select>
        <small style={{ color: '#5f5e5a' }}>
          这是发布前的必填项（平台上原文是"第1行的发货时间为必填项"），
          草稿态不保存，所以每次重跑都要填。它是对买家的承诺 ——
          所以我不会替你猜，你不选就不写。
        </small>
        {deliveryNote ? (
          <small style={{ color: deliveryNote.tone === 'ok' ? '#0f6e56' : '#854f0b' }}>
            {deliveryNote.text}
          </small>
        ) : null}
      </label>

      <div style={{ display: 'grid', gap: 6, marginBottom: 12 }}>
        <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input type="checkbox" checked={saveDraft} onChange={(event) => setSaveDraft(event.target.checked)} />
          执行完成后保存草稿（本流程不会发布商品）
        </label>
        <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input
            type="checkbox"
            checked={replaceMainImage}
            onChange={(event) => setReplaceMainImage(event.target.checked)}
          />
          替换草稿已有的主图（会先删掉草稿里现有的主图，再上传这批）
        </label>
        {replaceMainImage ? (
          <span style={{ color: '#854f0b', fontSize: 13 }}>
            注意：删除是不可撤销的。草稿里原有的主图会被真的删掉，回执里只留下它们的图片地址。
          </span>
        ) : null}
        <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input
            type="checkbox"
            checked={acknowledged}
            onChange={(event) => setAcknowledged(event.target.checked)}
            disabled={!saveDraft}
          />
          我已确认：本次只操作草稿，不会点击“我要发布”
        </label>
      </div>

      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
        {/* 有半填的阶梯档时把三个按钮都停掉：宁可让人先补完，也不要把半档发出去
            让后端回一条看不出所以然的校验错。 */}
        <button className="secondary-button" onClick={runPlan}
                disabled={busy || tierIncomplete || Boolean(draftTargetProblem)}>
          预演（不打开浏览器）
        </button>
        <button className="secondary-button" onClick={requestApproval}
                disabled={busy || tierIncomplete || Boolean(draftTargetProblem)}>
          申请执行（生成确认单）
        </button>
        <button
          className="primary-button"
          onClick={startRun}
          disabled={!canRun || tierIncomplete || Boolean(draftTargetProblem)}
          title={!approved ? '请先申请并通过确认单' : !status || !status.browser_available ? '浏览器执行器未启用' : ''}
        >
          执行填写
        </button>
      </div>

      {plan ? (
        <div style={{ marginTop: 16 }}>
          <h3>预演结果</h3>
          {/* 字段名要对准后端真正返回的：
              * 类目看 `category_name`（`category_id` 是平台那串数字编号，
                保存过草稿就会从地址里掉，拿它当"有没有类目"会永远显示未识别）；
              * 图片看 `main_images`（后端返回的是一组，没有 `main_image_path`
                这个字段 —— 读它会**永远显示"缺失"**，实测就是这么误报的）。 */}
          <p>
            草稿 {plan.draft_id || '（新建草稿，保存时由平台分配）'} · 类目{' '}
            {plan.category_name || plan.category_id || '未识别'} · 主图{' '}
            {(plan.main_images || []).length
              ? `${(plan.main_images || []).length} 张`
              : '没有'} · 详情图{' '}
            {(plan.detail_images || []).length
              ? `${(plan.detail_images || []).length} 张（${plan.detail_image_mode === 'append'
                ? '追加到现有详情之后' : '只在详情区为空时插入'}）`
              : '没有'} · 保存草稿：{plan.save_draft ? '请求' : '不请求'}
          </p>
          {plan.main_images_dropped ? (
            <p style={{ color: '#854f0b' }}>
              有 {plan.main_images_dropped} 张主图的文件不存在，已被剔除。
            </p>
          ) : null}
          {plan.detail_images_dropped ? (
            <p style={{ color: '#854f0b' }}>
              有 {plan.detail_images_dropped} 张详情图的文件不存在，已被剔除。
            </p>
          ) : null}
          {plan.media_not_written && plan.media_not_written.length ? (
            <p style={{ color: '#854f0b' }}>
              这 {plan.media_not_written.length} 张照片不会进草稿（既不是主图也不是详情图）：
              {plan.media_not_written.join('、')}。要它们生效，请回到上面把它们标成主图或详情图。
            </p>
          ) : null}
          <p>步骤：{(plan.steps || []).join('、')}</p>
          <p>
            将写入的字段：
            {Object.keys(plan.mapping || {}).length
              ? Object.entries(plan.mapping || {})
                .map(([key, value]) => `${key}=${mappingValue(key, value)}`).join(' · ')
              : '无（全部缺失，不会猜）'}
          </p>
          {plan.mapping_from_material && plan.mapping_from_material.length ? (
            <p><small style={{ color: '#5f5e5a' }}>来自资料：{plan.mapping_from_material.join('、')}</small></p>
          ) : null}
          {plan.mapping_overridden && plan.mapping_overridden.length ? (
            <p><small style={{ color: '#854f0b' }}>本次覆盖：{plan.mapping_overridden.join('、')}</small></p>
          ) : null}
          {plan.mapping_notes && plan.mapping_notes.length ? (
            <p><small style={{ color: '#5f5e5a' }}>资料备注：{plan.mapping_notes.join('；')}</small></p>
          ) : null}
          {plan.blocked_reasons && plan.blocked_reasons.length ? (
            <p style={{ color: '#854f0b' }}>待处理：{plan.blocked_reasons.join('；')}</p>
          ) : null}
        </div>
      ) : null}

      {approval ? (
        <div style={{ marginTop: 16 }} aria-label="执行确认单">
          <h3>执行确认单</h3>
          <p>
            状态：<strong style={{ color: (CONFIRMATION_TONES[approval.status] || {}).color }}>
              {(CONFIRMATION_TONES[approval.status] || { label: approval.status }).label}
            </strong>
            {' '}· 风险：高 · 过期时间：{new Date(approval.expires_at).toLocaleString()}
          </p>
          <p><small style={{ color: '#5f5e5a' }}>单号 {approval.confirmation_id}（同时出现在审批中心）</small></p>
          {approval.status === 'pending' ? (
            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
              <button className="primary-button" onClick={() => decide('approve')} disabled={busy}>
                通过这张单
              </button>
              <button className="secondary-button" onClick={() => decide('reject')} disabled={busy}>
                驳回
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      {receipt ? (
        <div style={{ marginTop: 16 }} role="status">
          <h3>
            执行结果：{STATUS_LABELS[receipt.status] || receipt.status}
            {receipt.status === 'RUNNING' ? '（正在执行）' : ''}
          </h3>
          <p>{receipt.message}</p>
          {receipt.risk_control ? (
            <div
              role="alert"
              style={{
                border: '1px solid #a32d2d',
                background: '#fcebeb',
                color: '#501313',
                padding: '10px 12px',
                borderRadius: 8,
                margin: '8px 0',
              }}
            >
              <strong>平台拦下了这次执行（{receipt.risk_control.kind}）—— 请不要重跑。</strong>
              <p style={{ margin: '6px 0 0' }}>
                {receipt.risk_control.detail}
              </p>
              <p style={{ margin: '6px 0 0' }}>
                重跑会再次冲击风控，而风控是按频率加码的：越撞越紧。
                请先接管浏览器把验证过掉，再决定要不要重跑。
              </p>
              <p style={{ margin: '6px 0 0' }}>{receipt.risk_control.handover}</p>
              {receipt.risk_control.url ? (
                <p style={{ margin: '6px 0 0' }}>
                  <small>当时页面：{receipt.risk_control.url}</small>
                </p>
              ) : null}
            </div>
          ) : null}
          <p>
            浏览器实际执行：{receipt.browser_executed ? '是' : '否'} · 草稿已保存：
            {receipt.platform_saved ? '是' : '否'} · 已发布：{receipt.published ? '是' : '否'}
          </p>
          {receipt.created_draft_id ? (
            <p style={{ color: '#0f6e56' }}>
              新草稿编号：<code>{receipt.created_draft_id}</code>
              {receipt.draft_bound_to_task
                ? ' —— 已记回这条资料任务，下次预演就会对着它写，不用再去平台里找。'
                : ' —— 这条任务的绑定没有更新成功，请手工记下这个编号。'}
            </p>
          ) : null}
          <ol style={{ listStyle: 'none', padding: 0, margin: 0 }}>
            {(receipt.steps || []).map((step) => (
              <StepRow key={step.name} step={step} />
            ))}
          </ol>
          {receipt.page_errors && receipt.page_errors.length ? (
            <p style={{ color: '#a32d2d' }}>页面校验错误：{receipt.page_errors.join('；')}</p>
          ) : null}
          {receipt.evidence && receipt.evidence.length ? (
            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginTop: 8 }}>
              {receipt.evidence.map((name) => (
                <a key={name} href={`${evidenceBase}/${name}`} target="_blank" rel="noreferrer">
                  <img
                    src={`${evidenceBase}/${name}`}
                    alt={name}
                    style={{ width: 160, border: '1px solid var(--border, #e5e5e5)' }}
                  />
                </a>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {receipt && receipt.manual_checklist && receipt.manual_checklist.length ? (
        <div style={{ marginTop: 20 }} aria-label="发布前人工清单">
          <h3>发布前人工清单</h3>
          <p>
            这些事项执行器不代填：{receipt.publish_note || '发布前请逐项处理。'}
            {receipt.publish_ready ? '' : '（当前不可发布）'}
          </p>
          {(() => {
            const draftId = receipt.created_draft_id || status?.draft_id;
            return draftId ? (
              <p>
                <a
                  href={`https://offer-new.1688.com/popular/publish.htm?draftId=${encodeURIComponent(draftId)}`}
                  target="_blank" rel="noreferrer"
                >
                  打开草稿页处理清单 →
                </a>
              </p>
            ) : null;
          })()}
          <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
            {receipt.manual_checklist.map((item) => {
              const tone = CHECKLIST_STATES[item.state] || CHECKLIST_STATES.not_reported_now;
              return (
                <li
                  key={item.key}
                  style={{ display: 'grid', gap: 2, padding: '6px 0', borderTop: '1px solid var(--border, #e5e5e5)' }}
                >
                  <span style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
                    <strong style={{ color: tone.color, minWidth: 84, fontWeight: 500 }}>{tone.label}</strong>
                    <span>{item.label}</span>
                  </span>
                  <small style={{ color: '#5f5e5a' }}>{item.reason}</small>
                  {CHECKLIST_HOWTO[item.key] ? (
                    <small style={{ color: '#0f6e56' }}>怎么处理：{CHECKLIST_HOWTO[item.key]}</small>
                  ) : null}
                  {item.detail ? (
                    <small style={{ color: '#5f5e5a' }}>本次信号：{item.detail}</small>
                  ) : null}
                </li>
              );
            })}
          </ul>
          <p style={{ marginTop: 8 }}>
            <small style={{ color: '#5f5e5a' }}>
              补完上面各项后：<b>不要「保存草稿」再重开</b> —— 发货地址和发货时间平台在草稿态不保存（实测会丢），
              直接拉到页面底部点「同意协议条款，我要发布」。发布由你人工点击，系统不会代点。
            </small>
          </p>
        </div>
      ) : null}
    </section>
  );
}
