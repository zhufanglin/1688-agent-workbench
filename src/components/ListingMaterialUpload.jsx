import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, Image as ImageIcon, LoaderCircle, Trash2, Upload, Wand2 } from 'lucide-react';
import { RiskNotice } from './UI';
import { uploadFile } from '../services/uploadAdapter.js';
import { listingApi } from '../services/listingApi.js';
import { newId } from '../utils/uid.js';
// 平台图片规则与图片工具抽到 listing/imageRules.js（阶段5），组件本体只留流程与渲染。
import { ACCEPTED, MAIN_SLOTS, PLATFORM_IMAGE_RULES, readImageSize, imageProblems } from './listing/imageRules.js';

const EMPTY_FORM = {
  product_id: '',
  store_name: '',
  category: '',
  title: '',
  description: '',
  attribute_name: '款式',
  attribute_value: '',
  minimum_order: '1',
  price: '',
  stock: '',
  shipping_template: '',
  dispatch_from: '',
  lead_time: '',
  draft_id: '',
  category_id: '',
  category_name: '',
  color_spec: '',
  height_spec: '',
  length_cm: '',
  width_cm: '',
  height_cm: '',
  weight_g: '',
};

function trimmed(form, key) {
  return String(form[key] ?? '').trim();
}

function positiveInt(form, key) {
  const value = Number(trimmed(form, key));
  return Number.isInteger(value) && value > 0 ? value : null;
}

/** 客户端先做一遍必填检查，避免用户点了提交才在服务端一条条撞校验。 */
function validate(form, files) {
  const problems = [];
  if (!files.length) problems.push('至少上传一张商品照片');
  for (const [key, label] of [
    ['product_id', '商品编号'], ['store_name', '店铺名称'], ['category', '类目'],
    ['title', '商品标题'], ['description', '商品描述'],
    ['shipping_template', '运费模板'], ['dispatch_from', '发货地'], ['lead_time', '发货时效'],
  ]) {
    if (!trimmed(form, key)) problems.push(`缺少${label}`);
  }
  if (!trimmed(form, 'attribute_name') || !trimmed(form, 'attribute_value')) {
    problems.push('至少填一条商品属性');
  }
  if (positiveInt(form, 'minimum_order') === null) problems.push('起订量必须是正整数');
  if (positiveInt(form, 'stock') === null) problems.push('库存必须是非负整数');
  if (!/^\d{1,9}\.\d{2}$/.test(trimmed(form, 'price'))) {
    problems.push('单价必须是两位小数，例如 29.90');
  }
  // 件重尺只收正整数。以前填 20.5 会被**悄悄丢掉**（构造 field_map 时判
  // `Number.isInteger` 不成立就跳过）—— 用户以为填了，其实没写进去，
  // 而回执里也不会有任何提示。静默丢输入比报错糟得多。
  for (const [key, label] of [['length_cm', '长(cm)'], ['width_cm', '宽(cm)'],
                              ['height_cm', '高(cm)'], ['weight_g', '重量(g)']]) {
    const raw = trimmed(form, key);
    if (raw && !(Number.isInteger(Number(raw)) && Number(raw) > 0)) {
      problems.push(`${label}只能填正整数（当前 ${raw}）；不填就留空，不会替你猜`);
    }
  }
  // 目标草稿编号**不再是必填**：留空代表"到时候新建一条草稿"。
  // 要求人先去 1688 手工建一条再回来粘编号，是这条链上最没道理的一步 ——
  // 平台自己会分配编号，而执行器能直接把「新建商品」页走完。
  // （真要写已有草稿，就在下面 03 里选「写入已有草稿」并粘编号。）
  const draftRef = parseDraftRef(form.draft_id);
  if (draftRef.hasOperatorNew) {
    problems.push(
      '这个地址带 operator=new，是「修改类目」留下的空白表单页，不是能写入的草稿；'
      + '请换成草稿页的地址，或留空改成新建一条草稿');
  }
  return problems;
}

// 商品资料里"普通输入框"的那一批。类目和标题单独渲染 —— 它们都需要额外控件：
//   类目：只能从平台查出来的路径里选（手打一串层级路径迟早打错一个词，
//         而类目错了整套发布表单都跟着错）；
//   标题：给「自己填 / AI 润色 / 看图帮我填」三条路。
const SIMPLE_FIELDS = [
  ['product_id', '商品编号（内部）', 'text'],
  ['store_name', '店铺名称', 'text'],
  ['attribute_name', '属性名', 'text'],
  ['attribute_value', '属性值', 'text'],
  ['minimum_order', '起订量', 'number'],
  ['price', '单价', 'money'],
  ['stock', '库存', 'number'],
  ['shipping_template', '运费模板', 'text'],
  ['dispatch_from', '发货地', 'text'],
  ['lead_time', '发货时效', 'text'],
];

/** 把用户敲的数字补成两位小数：`29.9` → `29.90`、`30` → `30.00`。
 *
 * 只在**失焦时**做，不在输入过程中做 —— 边打字边改会让人没法输入
 * （敲 `1` 就变成 `1.00`，接着敲 `2` 就成了 `1.002`）。
 * 改不动（空值、非数字）就原样留着，让提交时的校验去报错，不在这里瞎猜。
 */
function toMoney(raw) {
  const text = String(raw ?? '').trim();
  if (!text) return '';
  if (!/^\d+(\.\d{1,2})?$/.test(text)) return text;   // 有多余小数点之类：留给校验
  return Number(text).toFixed(2);
}

/** 从"用户粘进来的东西"里挑出草稿编号。
 *
 * 为什么需要它：字段叫「目标草稿编号」，但人手上通常只有**一条网址** ——
 * 从地址栏复制出来的那种。后端对这个字段没有格式校验，整条网址会被原样收下，
 * 然后执行器拿它去拼草稿地址（`?draftId=<整条网址>`），永远匹配不到页面，
 * 报出来的错还看不出是这个原因。所以在入口就把编号挑出来。
 *
 * 顺便认两件事：
 *   * `catId=数字` —— 平台的类目编号，能一起带出来就省得人再去找；
 *   * `operator=new` —— 这是「修改类目」那条路留下的空白表单地址，
 *     按项目约定它是"污染物"，要明确告诉用户而不是让他拿去用。
 */
export function parseDraftRef(raw) {
  const text = String(raw ?? '').trim();
  const draft = text.match(/draftId=([0-9a-zA-Z]+)/);
  const category = text.match(/catId=(\d+)/);
  return {
    draftId: draft ? draft[1] : text,
    categoryId: category ? category[1] : '',
    hasOperatorNew: /[?&]operator=new\b/.test(text),
    wasUrl: /^https?:\/\//i.test(text),
  };
}

export default function ListingMaterialUpload({ onCreated }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [files, setFiles] = useState([]);
  // 主图是**一组**（最多 MAIN_SLOTS 张），按这里的顺序进草稿的主图槽。
  // 以前这里是一个 `mainIndex` 单选 → 其余照片被标成 `sku`，
  // 而执行器只认 `main`/`detail`，于是"传 5 张只写 1 张"且**界面上看不出来**。
  const [mainIds, setMainIds] = useState([]);
  // 详情图：和主图一样是**一组**，但顺序有讲究 —— 详情页是连屏长图，
  // 这里的顺序就是它在详情页上的版面顺序。
  const [detailIds, setDetailIds] = useState([]);
  const [isTestData, setIsTestData] = useState(true);
  const [problems, setProblems] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState(null);
  const inputRef = useRef(null);

  // 平台类目：只放"从平台查到的"路径。initialOptions 是之前查过、缓存下来的。
  const [categories, setCategories] = useState([]);
  const [categoryKeyword, setCategoryKeyword] = useState('');
  const [categoryBusy, setCategoryBusy] = useState(false);
  const [categoryNote, setCategoryNote] = useState('');

  // 标题助手：只给候选，点了才填进去。
  const [titleCandidates, setTitleCandidates] = useState([]);
  const [titleBusy, setTitleBusy] = useState(false);
  const [titleNote, setTitleNote] = useState('');
  const [titleAvailable, setTitleAvailable] = useState(true);
  // 粘网址之后的一句话反馈（挑出了什么 / 这个地址能不能用）
  const [draftNote, setDraftNote] = useState('');
  // 「从已打开的草稿读取」：读到多条时列出来让人选，避免填错草稿。
  const [bindingChoices, setBindingChoices] = useState([]);
  const [bindingBusy, setBindingBusy] = useState(false);
  const [bindingNote, setBindingNote] = useState('');

  const set = (key) => (event) => setForm((current) => ({ ...current, [key]: event.target.value }));

  /** 把读到的绑定值填进去。
   *
   * 类目编号读不到是常事（平台保存草稿后会跳转、顺手把地址里的 catId 洗掉），
   * 这时**保留用户已经填过的值**，不清空 —— 清空等于把人家填过的东西删掉。
   */
  const applyBinding = (item) => {
    setForm((current) => ({
      ...current,
      draft_id: item.draft_id || current.draft_id,
      category_id: item.category_id || current.category_id,
      category_name: item.category_name || current.category_name,
    }));
    setBindingChoices([]);
    const bits = [`已从草稿「${item.title || item.draft_id}」读出编号`];
    if (item.category_name) bits.push(`类目「${item.category_name}」`);
    if (!item.category_id) bits.push('这条草稿的地址里没有类目编号，留空即可');
    if (item.note) bits.push(item.note);
    setBindingNote(`${bits.join('，')}。`);
  };

  /** 读**当前已经打开的**那条草稿页。只读：不会开新页、也不会动那一页。 */
  const readBinding = async () => {
    setBindingNote('');
    setBindingChoices([]);
    setBindingBusy(true);
    try {
      const data = await listingApi.readDraftBinding();
      const usable = (data.items || []).filter((item) => item.usable);
      if (!usable.length) {
        setBindingNote((data.notes || []).join('；') || '没找到可用的草稿页。');
        return;
      }
      // 只有一条就直接填；多条**必须让人选** —— 填错草稿号是要靠执行器报错才发现的。
      if (usable.length === 1) {
        applyBinding(usable[0]);
        return;
      }
      setBindingChoices(usable);
      setBindingNote(`读到 ${usable.length} 条草稿，请选一条：`);
    } catch (err) {
      setBindingNote(err.message || '读取失败');
    } finally {
      setBindingBusy(false);
    }
  };

  useEffect(() => {
    // 已查过的类目：直接给出来，省得重新开浏览器。
    listingApi.listCategories()
      .then((data) => {
        setCategories(data.items || []);
        if (data.notes?.length) setCategoryNote(data.notes.join('；'));
      })
      .catch(() => setCategoryNote('读取已缓存的平台类目失败，可点「查平台类目」重试'));
    listingApi.titleStatus()
      .then((data) => setTitleAvailable(Boolean(data.available)))
      .catch(() => setTitleAvailable(false));
  }, []);

  const searchCategory = async () => {
    const keyword = categoryKeyword.trim();
    if (!keyword) {
      setCategoryNote('先写一个关键词，比如「纸盒」');
      return;
    }
    setCategoryBusy(true);
    setCategoryNote('正在平台上查类目…（会开一次浏览器，第一次可能要十几秒）');
    try {
      const data = await listingApi.searchCategories(keyword);
      const items = data.items || [];
      setCategories((current) => {
        const seen = new Set(current.map((item) => item.path));
        return [...current, ...items.filter((item) => !seen.has(item.path))];
      });
      // 查到的第一候选自动选中，用户仍可在下拉里换 —— 少点一步，但决定权还在他手上。
      if (items.length) setForm((current) => ({ ...current, category: items[0].path }));
      setCategoryNote(items.length
        ? `平台返回 ${items.length} 条类目路径${data.cached ? '（用的是缓存）' : ''}`
        : (data.notes?.join('；') || `平台没有返回「${keyword}」的类目`));    } catch (err) {
      setCategoryNote(err.message);
    } finally {
      setCategoryBusy(false);
    }
  };

  const askTitleAssist = async (mode) => {
    setTitleBusy(true);
    setTitleNote(mode === 'polish' ? '正在润色…' : '正在读图…');
    setTitleCandidates([]);
    try {
      const ready = files.filter((item) => item.status === 'ready' && item.fileId);
      const data = await listingApi.suggestTitle({
        mode,
        title: form.title,
        file_ids: mode === 'from_images'
          ? ready.slice(0, 3).map((item) => item.fileId)
          : null,
        facts: {
          store_name: form.store_name,
          category: form.category,
          attributes: { [trimmed(form, 'attribute_name')]: trimmed(form, 'attribute_value') },
          minimum_order: positiveInt(form, 'minimum_order'),
          description: form.description,
        },
      });
      setTitleCandidates(data.candidates || []);
      const seen = data.seen_text?.length ? `图上读到：${data.seen_text.join('、')}` : '';
      setTitleNote([data.candidates?.length ? '' : '模型没给出候选', seen]
        .filter(Boolean).join('　') || '');
    } catch (err) {
      setTitleNote(err.message);
    } finally {
      setTitleBusy(false);
    }
  };

  const useCandidate = (title) => {
    setForm((current) => ({ ...current, title }));
    setTitleCandidates([]);
    setTitleNote('已填入标题框 —— 你还可以继续改。');
  };

  const addFiles = async (chosen) => {
    // 先把「File → 尺寸」配成对，再进 state。
    // 原来这里是用 `chosen.filter(...)[offset]` 反查原始 File 的 —— 只要中间
    // 跳过任意一张（格式不对、读尺寸失败），下标就整体错位，**会把 A 的图当成 B 传上去**。
    // 现在直接把 file 带在条目上，不猜。
    const picked = [];
    for (const file of chosen) {
      if (!ACCEPTED.includes(file.type)) {
        setError(`${file.name}：平台只接受 ${PLATFORM_IMAGE_RULES.formats}，请先转换格式`);
        continue;
      }
      try {
        picked.push({ file, size: await readImageSize(file) });
      } catch (err) {
        // 一张坏图不许带走整批。
        setError(`${file.name}：读取这张照片失败（${err?.message || err}），已跳过`);
      }
    }
    if (!picked.length) return;

    const accepted = picked.map(({ file, size }) => ({
      id: newId(), name: file.name, status: 'uploading', progress: 0, error: '',
      width: size.width, height: size.height, bytes: file.size,
      // 本地预览地址：**立刻**就能看到图，不用等上传完，也不用再拉一次服务器。
      // 用 object URL 而不是把文件读成 base64 —— 后者会把 5MB 的图变成 7MB 的字符串
      // 挂在 state 里，几张就够卡了。
      previewUrl: URL.createObjectURL(file),
      // 原始 File 跟着条目走，上传时不需要再回头去猜是哪一个。
      raw: file,
    }));
    setFiles((current) => [...current, ...accepted]);
    // 新传上来的照片自动占用还没满的主图位：一组彩盒素材就是 5 张主图，
    // 让用户再点 5 下才能表达"这 5 张都是主图"是说不过去的。
    // 多出 5 个位的不自动选 —— 平台没有第 6 个位，选了也写不进去。
    setMainIds((current) => {
      const room = MAIN_SLOTS - current.length;
      if (room <= 0) return current;
      return [...current, ...accepted.slice(0, room).map((entry) => entry.id)];
    });
    await Promise.all(accepted.map(async (entry) => {
      const patch = (changes) => setFiles((current) => current.map(
        (item) => (item.id === entry.id ? { ...item, ...changes } : item)));
      try {
        const result = await uploadFile(entry.raw, { onProgress: (value) => patch({ progress: Math.round(value) }) }).promise;
        if (typeof result?.id !== 'string' || !result.id.trim()) {
          throw new Error('上传未返回有效图片编号，请移除这张图片后重新上传');
        }
        patch({ status: 'ready', fileId: result.id, sha256: result.sha256 });
      } catch (err) {
        patch({ status: 'failed', error: err.message || '上传失败' });
      }
    }));
  };

  const removeFile = (entry) => {
    // object URL 不主动释放会一直占着内存（而且它指向的原文件也被钉住不放）。
    // 移掉一张图时必须把它一起撤销。
    if (entry.previewUrl) URL.revokeObjectURL(entry.previewUrl);
    setMainIds((current) => current.filter((id) => id !== entry.id));
    setDetailIds((current) => current.filter((id) => id !== entry.id));
    setFiles((current) => current.filter((item) => item.id !== entry.id));
  };

  /** 把某张照片加进/移出主图组。顺序就是主图槽的顺序，所以是追加而不是"替换"。
   *
   * 主图与详情图**互斥**：一张照片只能占一边。服务端按 `role` 把每张素材分进
   * 恰好一个桶，两边都标不会"两处都传"，只会让人以为都传了 —— 又是静默丢数据。
   */
  const toggleMain = (entry) => {
    if (entry.status !== 'ready') return;
    setMainIds((current) => {
      if (current.includes(entry.id)) return current.filter((id) => id !== entry.id);
      if (current.length >= MAIN_SLOTS) {
        setError(`平台只有 ${MAIN_SLOTS} 个主图位，已经用满。先取消一张，再把这张加进来。`);
        return current;
      }
      setDetailIds((ids) => ids.filter((id) => id !== entry.id));
      return [...current, entry.id];
    });
  };

  /** 把某张照片加进/移出详情图组。顺序 = 详情页上的版面顺序。 */
  const toggleDetail = (entry) => {
    if (entry.status !== 'ready') return;
    setDetailIds((current) => {
      if (current.includes(entry.id)) return current.filter((id) => id !== entry.id);
      setMainIds((ids) => ids.filter((id) => id !== entry.id));
      return [...current, entry.id];
    });
  };

  /** 这张图在界面上用哪个地址显示。
   *
   * 优先本地 object URL（瞬时、不占带宽），没有就退回服务器的内容地址
   * （`/api/files/<id>/content?inline=true`）—— 这样即使预览 URL 丢了，
   * 用户看到的也还是**真实上传成功的那张图**，而不是一个占位图标。
   */
  const thumbUrl = (entry) => entry.previewUrl
    || (entry.fileId ? `/api/files/${encodeURIComponent(entry.fileId)}/content?inline=true` : '');

  const submit = async () => {
    setError('');
    const ready = files.filter((item) => item.status === 'ready' && item.fileId);
    const found = validate(form, ready);
    if (files.some((item) => item.status === 'uploading')) found.push('图片仍在上传，请上传完成后提交');
    if (files.some((item) => item.status === 'ready' && !item.fileId)) {
      found.push('部分图片缺少上传编号，请移除后重新上传');
    }
    if (files.some((item) => item.status === 'uploading')) found.unshift('还有照片在上传中');
    // 平台对主图有硬要求，先在这里拦住——否则会一路填到"保存草稿"才被平台的前端校验挡住。
    const mainEntries = mainIds
      .map((id) => files.find((item) => item.id === id))
      .filter(Boolean);
    if (!mainEntries.length) {
      found.push(`至少要选 1 张主图（平台主图位最多 ${MAIN_SLOTS} 个）`);
    }
    for (const entry of mainEntries) {
      if (entry.status !== 'ready') {
        found.push(`被选为主图的「${entry.name}」还没有上传成功`);
        continue;
      }
      const baseProblems = imageProblems(entry, { asMain: false });
      const mainProblems = imageProblems(entry, { asMain: true });
      if (baseProblems.length || mainProblems.length) {
        found.push(
          `主图「${entry.name}」不符合平台要求：${[...baseProblems, ...mainProblems].join('；')}。`
          + '请先把它裁成 1:1、边长 ≥800px 再上传（平台会在保存时拦下不合格的主图）。');
      }
    }
    // **既不是主图也不是详情图的照片一张都不会进草稿。** 以前这件事是静默的
    // （传 5 张只有第 1 张进得去，界面上看不出来），所以这里宁可拦住，
    // 也要让人自己决定：把它设成主图/详情图，或者删掉。
    const unused = files.filter(
      (item) => item.status === 'ready' && item.fileId
        && !mainIds.includes(item.id) && !detailIds.includes(item.id));
    if (unused.length) {
      found.push(
        `有 ${unused.length} 张照片既不是主图也不是详情图（${unused.map((item) => item.name).join('、')}）——`
        + '本流程只写这两处，它们不会进入草稿。请把它们设成主图或详情图，或先移除。');
    }
    setProblems(found);
    if (found.length) return;
    // file_ids 只含上传成功的照片，所以主图序号必须按同一口径重新定位，
    // 不能直接拿 files 的下标去当 main_indices（中间有失败项时会指错图）。
    const readyMainIndices = mainEntries.map(
      (entry) => ready.findIndex((item) => item.id === entry.id) + 1);
    // 详情图同理：**按 ready 列表的顺序**给序号，也就是详情页上的版面顺序。
    const readyDetailIndices = detailIds
      .map((id) => files.find((item) => item.id === id))
      .filter((entry) => entry && entry.status === 'ready' && entry.fileId)
      .map((entry) => ready.findIndex((item) => item.id === entry.id) + 1);

    const specs = {};
    const fieldMap = {};
    for (const key of ['color_spec', 'height_spec']) {
      if (trimmed(form, key)) fieldMap[key] = trimmed(form, key);
    }
    for (const key of ['length_cm', 'width_cm', 'height_cm', 'weight_g']) {
      const value = Number(trimmed(form, key));
      if (trimmed(form, key) && Number.isInteger(value) && value > 0) fieldMap[key] = value;
    }
    specs[trimmed(form, 'attribute_name')] = trimmed(form, 'attribute_value');

    const product = {
      schema_version: 'listing.local.v1',
      platform: '1688',
      test_data: isTestData,
      product_id: trimmed(form, 'product_id'),
      store_name: trimmed(form, 'store_name'),
      category: trimmed(form, 'category'),
      title: trimmed(form, 'title'),
      description: trimmed(form, 'description'),
      attributes: specs,
      minimum_order: positiveInt(form, 'minimum_order'),
      logistics: {
        shipping_template: trimmed(form, 'shipping_template'),
        dispatch_from: trimmed(form, 'dispatch_from'),
        lead_time: trimmed(form, 'lead_time'),
      },
      // media 与 platform_binding 由服务端组装：照片会被资料包重命名，
      // 调用方给不出正确的相对路径与哈希。
      skus: [{
        id: 'SKU-1',
        specs,
        price: trimmed(form, 'price'),
        stock: positiveInt(form, 'stock'),
      }],
    };
    const platform_binding = {
      // **空字符串不算"没填"**：资料契约只接受"非空文字或 null"，
      // 发一个 '' 会让整条任务被判 INVALID（实测踩到：草稿号留空建任务直接校验不过）。
      // 留空的语义是"到时候新建一条草稿"，对应的就是这个 null。
      draft_id: trimmed(form, 'draft_id') || null,
      category_id: trimmed(form, 'category_id') || null,
      // 类目名称：留空就用上面「商品类目」下拉里选中的那条路径。
      // 它是**从平台查出来的**值，不是我们编的 —— 顺手带上，省一次手工复制；
      // 而带上之后，执行器就能拿它跟表单上读到的类目做交叉核对。
      category_name: trimmed(form, 'category_name') || trimmed(form, 'category') || null,
      field_map: fieldMap,
    };

    setBusy(true);
    try {
      const data = await listingApi.createTaskFromUploads({
        file_ids: ready.map((item) => item.fileId),
        // 一组主图（1 起，按顺序）。服务端据此把这几张标成 role=main。
        main_indices: readyMainIndices,
        main_index: readyMainIndices[0],
        // 详情图（1 起，按顺序 = 详情页版面顺序），服务端标 role=detail。
        detail_indices: readyDetailIndices,
        product,
        platform_binding,
      });
      setCreated(data);
      // 任务已经建好，把这一批填的东西**全部清掉**（照片也清）。
      // 以前照片会留下，于是"再点一次创建"会拿同一批照片建出第二个任务 ——
      // 而界面上看不出自己刚建过一条（横幅写的是上一条的编号）。
      clearWizard();
      onCreated?.(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const clearWizard = () => {
    // 先把还在的预览地址撤掉，再清 state —— 顺序反了就找不到它们了。
    files.forEach((entry) => { if (entry.previewUrl) URL.revokeObjectURL(entry.previewUrl); });
    setForm(EMPTY_FORM);
    setFiles([]);
    setMainIds([]);
    setDetailIds([]);
    setProblems([]);
    setError('');
    // 标题候选和提示要一起清掉：它们对应的是**上一份**资料，
    // 留着会让人以为那些标题是按现在这份资料算出来的。
    setTitleCandidates([]);
    setTitleNote('');
    setDraftNote('');
  };

  /** 清空按钮 + 建档成功后共用同一套清理，行为只有一处定义。 */
  const reset = () => {
    clearWizard();
    setCreated(null);
  };

  return (
    <section className="panel listing-upload-panel" id="listing-upload" aria-label="上传商品照片建资料任务">
      <div className="panel-heading">
        <div>
          <span>01 / 商品资料</span>
          <h2>上传素材，整理商品资料</h2>
        </div>
        <button id="listing-upload-toggle" aria-expanded={open} className="secondary-button" onClick={() => setOpen((value) => !value)}>
          {open ? '收起' : '展开上传'}
        </button>
      </div>
      <p className="listing-section-help">上传照片并填写商品信息，校验通过后即可准备店铺草稿。</p><div className="listing-upload-hints"><span>PNG / JPEG / BMP</span><span>单张小于 5MB</span><span>主图 1:1 · 至少 800px</span></div>

      {open ? (
        <>
          {error ? <p role="alert" style={{ color: '#a32d2d' }}>{error}</p> : null}
          {problems.length ? (
            <div style={{ color: '#854f0b', marginBottom: 12 }}>
              <strong>还差这些：</strong>
              <ul>{problems.map((item) => <li key={item}>{item}</li>)}</ul>
            </div>
          ) : null}

          <h3>1. 商品照片</h3>
          <p><small style={{ color: '#5f5e5a' }}><b>必填 · 至少选 1 张主图</b>（主图位最多见上方）；主图必须 1:1、边长 ≥800px，不合规会在保存草稿时被平台拦下。</small></p>
          <label className="listing-file-picker">
            <Upload size={20} />
            <span>选择照片（PNG / JPEG / BMP，可多选）</span>
            <input
              ref={inputRef}
              type="file"
              accept={ACCEPTED.join(',')}
              multiple
              onChange={(event) => {
                addFiles(Array.from(event.target.files || []));
                event.target.value = '';
              }}
            />
          </label>

          {files.length ? (
            <p><small style={{ color: '#5f5e5a' }}>
              <b>点某一张图</b>即可把它加进/移出主图组（主图标绿并编号）；
              详情图用图下方的「用作详情图」勾选（标蓝并编号，顺序就是详情页上的版面顺序）。
              一张照片只能占一边。一组彩盒素材的 5 张通常是主图，传上来时会自动占用主图位；
              平台一共只有 {MAIN_SLOTS} 个主图位。既不是主图也不是详情图的照片<b>不会进草稿</b>。
            </small></p>
          ) : null}

          {files.length ? (
            <ul style={{ listStyle: 'none', padding: 0, margin: '12px 0',
                         display: 'flex', flexWrap: 'wrap', gap: 12 }}>
              {files.map((entry) => {
                const slot = mainIds.indexOf(entry.id);
                const isMain = slot >= 0;
                const detailSlot = detailIds.indexOf(entry.id);
                const isDetail = detailSlot >= 0;
                const asMainProblems = isMain ? imageProblems(entry, { asMain: true }) : [];
                const url = thumbUrl(entry);
                return (
                  <li key={entry.id}
                      style={{ width: 150, display: 'grid', gap: 6,
                               padding: 8,
                               border: `1px solid ${isMain ? '#0f6e56' : isDetail ? '#185fa5' : 'var(--border, #e5e5e5)'}`,
                               borderRadius: 8 }}>
                    {/* 图点一下就切主图：比让人去找那行小字直观得多。
                        但仍然保留一个可聚焦的勾选圈（键盘和读屏要用）。 */}
                    <div
                      onClick={() => toggleMain(entry)}
                      title={entry.status === 'ready'
                        ? (isMain ? '点这张图把它移出主图组' : '点这张图把它加进主图组')
                        : undefined}
                      style={{ position: 'relative', width: '100%', aspectRatio: '1 / 1',
                               background: '#f4f3ef', borderRadius: 6, overflow: 'hidden',
                               cursor: entry.status === 'ready' ? 'pointer' : 'default' }}
                    >
                      {url ? (
                        <img src={url} alt={entry.name}
                             style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />
                      ) : (
                        <span style={{ display: 'grid', placeItems: 'center', height: '100%', color: '#5f5e5a' }}>
                          <ImageIcon size={22} />
                        </span>
                      )}
                      {isMain ? (
                        <span style={{ position: 'absolute', left: 6, top: 6, padding: '1px 6px',
                                       borderRadius: 4, background: '#0f6e56', color: '#fff', fontSize: 12 }}>
                          主图 {slot + 1}
                        </span>
                      ) : isDetail ? (
                        <span style={{ position: 'absolute', left: 6, top: 6, padding: '1px 6px',
                                       borderRadius: 4, background: '#185fa5', color: '#fff', fontSize: 12 }}>
                          详情 {detailSlot + 1}
                        </span>
                      ) : (
                        <span style={{ position: 'absolute', left: 6, top: 6, padding: '1px 6px',
                                       borderRadius: 4, background: 'rgba(0,0,0,.55)', color: '#fff', fontSize: 12 }}>
                          不用
                        </span>
                      )}
                      {entry.status === 'uploading' ? (
                        <span style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center',
                                       background: 'rgba(0,0,0,.45)', color: '#fff', fontSize: 12 }}>
                          上传中 {entry.progress}%
                        </span>
                      ) : null}
                      {entry.status === 'failed' ? (
                        <span style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center',
                                       background: 'rgba(163,45,45,.85)', color: '#fff', fontSize: 12,
                                       textAlign: 'center', padding: 6 }}>
                          上传失败
                        </span>
                      ) : null}
                    </div>

                    <span style={{ fontSize: 12, color: '#5f5e5a', wordBreak: 'break-all' }}>
                      {entry.name}
                    </span>
                    <small style={{ color: '#5f5e5a' }}>
                      {entry.status === 'ready'
                        ? `已上传${entry.width ? ` · ${entry.width}×${entry.height}` : ''}`
                        : entry.status === 'failed' ? entry.error : ''}
                    </small>
                    {asMainProblems.length ? (
                      <small style={{ color: '#a32d2d' }}>
                        作为主图不合格：{asMainProblems.join('；')}
                      </small>
                    ) : null}
                    <span style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                      <label style={{ display: 'flex', gap: 4, alignItems: 'center', fontSize: 12 }}>
                        <input
                          type="checkbox"
                          aria-label={`把 ${entry.name} 用作主图`}
                          checked={isMain}
                          disabled={entry.status !== 'ready'}
                          onChange={() => toggleMain(entry)}
                        />
                        用作主图{isMain ? `（第 ${slot + 1} 张）` : ''}
                      </label>
                      <label style={{ display: 'flex', gap: 4, alignItems: 'center', fontSize: 12 }}>
                        <input
                          type="checkbox"
                          aria-label={`把 ${entry.name} 用作详情图`}
                          checked={isDetail}
                          disabled={entry.status !== 'ready'}
                          onChange={() => toggleDetail(entry)}
                        />
                        用作详情图{isDetail ? `（第 ${detailSlot + 1} 张）` : ''}
                      </label>
                      <span style={{ flex: 1 }} />
                      {entry.status === 'uploading' ? <LoaderCircle size={14} className="spin" /> : null}
                      {entry.status === 'ready' ? <CheckCircle2 size={14} style={{ color: '#0f6e56' }} /> : null}
                      {entry.status === 'failed' ? <AlertCircle size={14} style={{ color: '#a32d2d' }} /> : null}
                      <button className="icon-button danger" aria-label={`移除 ${entry.name}`}
                              onClick={() => removeFile(entry)}>
                        <Trash2 size={14} />
                      </button>
                    </span>
                  </li>
                );
              })}
            </ul>
          ) : null}

          <h3>2. 商品资料</h3>
          <p><small style={{ color: '#5f5e5a' }}>这些是"平台有、资料里必须说清"的事实，服务端不会替你编。</small></p>
          {/* 「必填」和「会写进草稿」不是一回事，而界面上原来一个字都不说。
              人填完 9 个框，以为 9 个都会出现在草稿里，结果只有 2 个写进去了。 */}
          <p><small style={{ color: '#5f5e5a' }}>
            <b>会真的写进草稿的</b>：商品标题、主图、详情图、单价/价格阶梯、库存，
            以及下面「4. 要写进草稿的字段」里填了的那几项。<br />
            <b>只做资料留存、不会写进草稿的</b>：商品编号、店铺名称、商品描述、
            运费模板、发货地、发货时效、属性名/属性值 —— 平台的草稿表单上没有对应的位置。
            它们仍然要填（这份资料本身要能被人看懂），但别指望在草稿里看到它们。
          </small></p>

          <div style={{ display: 'grid', gap: 6, marginBottom: 12 }}>
            商品类目（只能从平台查到的路径里选 —— 手打一串层级路径，错一个词就是另一个类目）
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <select
                aria-label="商品类目"
                value={form.category}
                disabled={busy}
                onChange={(event) => setForm((current) => ({ ...current, category: event.target.value }))}
                style={{ minWidth: 320, flex: '1 1 320px' }}
              >
                <option value="">
                  {categories.length ? '（请选择平台类目）' : '（还没有类目，请先点右边「查平台类目」）'}
                </option>
                {categories.map((item) => (
                  <option key={item.path} value={item.path}>{item.path}</option>
                ))}
              </select>
              <input
                aria-label="类目关键词"
                placeholder="关键词，如 纸盒"
                value={categoryKeyword}
                disabled={busy || categoryBusy}
                onChange={(event) => setCategoryKeyword(event.target.value)}
                onKeyDown={(event) => { if (event.key === 'Enter') searchCategory(); }}
                style={{ width: 160 }}
              />
              <button
                className="secondary-button"
                onClick={searchCategory}
                disabled={busy || categoryBusy}
              >
                {categoryBusy ? '查询中…' : '查平台类目'}
              </button>
            </div>
            {categoryNote ? <small style={{ color: '#5f5e5a' }}>{categoryNote}</small> : null}
            {form.category ? (
              <small style={{ color: '#0f6e56' }}>当前选中：{form.category}</small>
            ) : null}
          </div>

          <div style={{ display: 'grid', gap: 6, marginBottom: 12 }}>
            商品标题（就是买家看到的那一句）
            <input
              aria-label="商品标题"
              maxLength={80}
              value={form.title}
              disabled={busy}
              onChange={set('title')}
            />
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <button
                className="secondary-button"
                onClick={() => askTitleAssist('polish')}
                disabled={busy || titleBusy || !form.title.trim() || !titleAvailable}
                title={titleAvailable ? '按已填的资料优化标题，不编造资料里没有的卖点'
                                      : '未配置模型密钥，标题助手不可用'}
              >
                {titleBusy ? '处理中…' : 'AI 润色'}
              </button>
              <button
                className="secondary-button"
                onClick={() => askTitleAssist('from_images')}
                disabled={busy || titleBusy || !titleAvailable
                          || !files.some((item) => item.status === 'ready' && item.fileId)}
                title="读图上真实印着的文字来拟标题；图上看不出来的不会写"
              >
                看图帮我填
              </button>
              <small style={{ color: '#5f5e5a' }}>
                也可以自己写。AI 只给候选，你点哪条才用哪条。
              </small>
            </div>
            {titleNote ? <small style={{ color: '#5f5e5a' }}>{titleNote}</small> : null}
            {titleCandidates.map((item) => (
              <div key={item.title}
                   style={{ display: 'grid', gap: 2, padding: '6px 0',
                            borderTop: '1px solid var(--border, #e5e5e5)' }}>
                <span>
                  {item.title}
                  <small style={{ color: '#5f5e5a' }}>（{item.chars} 字）</small>
                  {item.over_limit
                    ? <small style={{ color: '#a32d2d' }}> 超过 38 字，平台会截断</small>
                    : null}
                </span>
                {item.reason ? <small style={{ color: '#5f5e5a' }}>{item.reason}</small> : null}
                <button className="secondary-button compact" onClick={() => useCandidate(item.title)}>
                  用这条
                </button>
              </div>
            ))}
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
            {SIMPLE_FIELDS.map(([key, label, kind]) => (
              <label key={key} style={{ display: 'grid', gap: 4 }}>
                {kind === 'money' ? '单价（两位小数）' : label}
                <input
                  aria-label={kind === 'money' ? '单价（两位小数）' : label}
                  type={kind === 'number' ? 'number' : 'text'}
                  value={form[key]}
                  disabled={busy}
                  onChange={set(key)}
                  onBlur={kind === 'money'
                    ? (event) => setForm((current) => ({ ...current, [key]: toMoney(event.target.value) }))
                    : undefined}
                  placeholder={kind === 'money' ? '29.90' : undefined}
                />
                {kind === 'money' ? (
                  <small style={{ color: '#5f5e5a' }}>
                    离开输入框会自动补成两位小数（29.9 → 29.90）。
                  </small>
                ) : null}
              </label>
            ))}
          </div>
          <label style={{ display: 'grid', gap: 4, marginTop: 10 }}>
            商品描述
            <textarea aria-label="商品描述" value={form.description} disabled={busy} onChange={set('description')} />
          </label>

          <h3>3. 平台绑定（可留空）</h3>
          <p><small style={{ color: '#5f5e5a' }}>
            <b>留空就行。</b>留空表示"到时候新建一条草稿" —— 只要你的 Chrome 登录着 1688，
            执行时执行器自己会走完「新建商品」，保存那一下平台会把草稿编号分配出来，
            再自动记回这条资料任务。所以不必先去平台手工建一条。<br />
            要写<b>已有</b>的那一条草稿，才需要在这里填编号：打开那条草稿、从地址栏复制，
            <b>整条网址直接粘进来也行</b> —— 我会把编号挑出来，顺带把类目编号一起认出来。
            地址里带 <code>operator=new</code> 的是「修改类目」留下的空白表单页，不是能写入的草稿。
          </small></p>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', margin: '0 0 10px' }}>
            <button
              type="button"
              className="secondary-button"
              onClick={readBinding}
              disabled={busy || bindingBusy}
            >
              <Wand2 size={16} />{bindingBusy ? '正在读取…' : '读取已打开的草稿'}
            </button>
            <small style={{ color: '#5f5e5a' }}>
              不用去地址栏抠字符：先在 Chrome 里打开那条草稿，点这里把编号与类目读过来。
            </small>
          </div>
          {bindingChoices.length ? (
            <div style={{ display: 'grid', gap: 6, marginBottom: 8 }}>
              {bindingChoices.map((item) => (
                <button
                  key={item.url || item.draft_id}
                  type="button"
                  className="secondary-button"
                  style={{ textAlign: 'left' }}
                  onClick={() => applyBinding(item)}
                >
                  {item.title || '（无标题草稿）'} · {item.draft_id}
                  {item.category_name ? ` · ${item.category_name}` : ''}
                </button>
              ))}
            </div>
          ) : null}
          {bindingNote ? (
            <small style={{
              color: /没找到|连不上|失败|没有可用/.test(bindingNote) ? '#a32d2d' : '#0f6e56',
              display: 'block',
              marginBottom: 8,
            }}>
              {bindingNote}
            </small>
          ) : null}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
            <label style={{ display: 'grid', gap: 4 }}>
              目标草稿编号
              <input
                aria-label="目标草稿编号"
                placeholder="6aa66093e4b0b49e2e8873c4，或直接粘整条网址"
                value={form.draft_id}
                disabled={busy}
                onChange={set('draft_id')}
                onBlur={(event) => {
                  const parsed = parseDraftRef(event.target.value);
                  setForm((current) => ({
                    ...current,
                    draft_id: parsed.draftId,
                    // 只补空的，不覆盖用户自己填过的类目编号
                    category_id: current.category_id || parsed.categoryId,
                  }));
                  setDraftNote(parsed.wasUrl
                    ? (parsed.hasOperatorNew
                      ? '这条地址带 operator=new，是「修改类目」的空白表单页。请改用草稿箱里那条草稿的地址。'
                      : `已从网址里取出草稿编号 ${parsed.draftId}${parsed.categoryId ? `，类目编号 ${parsed.categoryId}` : ''}`)
                    : (parsed.hasOperatorNew
                      ? '这条地址带 operator=new，不是能写入的草稿页。'
                      : ''));
                }}
              />
            </label>
            {[['category_id', '平台类目编号'], ['category_name', '平台类目名称']].map(([key, label]) => (
              <label key={key} style={{ display: 'grid', gap: 4 }}>
                {label}
                <input aria-label={label} value={form[key]} disabled={busy} onChange={set(key)} />
              </label>
            ))}
          </div>
          {draftNote ? (
            <small style={{ color: draftNote.includes('operator=new') ? '#a32d2d' : '#0f6e56' }}>
              {draftNote}
            </small>
          ) : null}

          <h3>4. 要写进草稿的字段</h3>
          <p><small style={{ color: '#5f5e5a' }}>
            <b>留空即不写，执行器不会猜。</b> 类目属性、发货地址、发货时间不在可代填范围内。
            长宽高与重量<b>只收正整数</b>（不填就留空）。
            纸盒这类工业品类目的表单上有「长(cm)/宽(cm)/高(cm)/重量(g)」四栏，填这四个；
            「颜色规格 / 高度规格」是消费品表单的栏位，在纸盒这张表单上不存在 ——
            填了也不会写进去，回执会如实写成"这张表单没有这一栏，需要人工填"。
          </small></p>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 10 }}>
            {[
              ['color_spec', '颜色规格'], ['height_spec', '高度规格'],
              ['length_cm', '长(cm)'], ['width_cm', '宽(cm)'], ['height_cm', '高(cm)'], ['weight_g', '重量(g)'],
            ].map(([key, label]) => (
              <label key={key} style={{ display: 'grid', gap: 4 }}>
                {label}
                <input aria-label={label} value={form[key]} disabled={busy} onChange={set(key)} />
              </label>
            ))}
          </div>

          <label style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 12 }}>
            <input type="checkbox" checked={isTestData} onChange={(event) => setIsTestData(event.target.checked)} />
            这批是测试资料（价格、库存等不代表真实供货条件）
          </label>

          <RiskNotice title="不会发布商品">
            建任务只是把资料整理并校验；真正写进店铺草稿还要另过一次人工确认单，发布必须人工在 1688 后台完成。
          </RiskNotice>

          <div style={{ display: 'flex', gap: 12, marginTop: 12, flexWrap: 'wrap' }}>
            <button className="primary-button" onClick={submit} disabled={busy}>
              {busy ? '正在上传并建任务…' : '创建资料任务'}
            </button>
            <button className="secondary-button" onClick={reset} disabled={busy}>清空</button>
          </div>

          {created ? (
            <div role="status" style={{ marginTop: 12 }}>
              <p style={{ color: '#0f6e56' }}>
                <CheckCircle2 size={15} /> 资料任务已建立：<code>{created.task_id}</code>
                （校验 {created.validation.status}）
              </p>
              {created.validation.status !== 'VALID' ? (
                <p style={{ color: '#854f0b' }}>
                  校验未通过：{(created.validation.issues || []).join('；')}
                </p>
              ) : (
                <p>已自动选中，可在下方直接预演与执行。</p>
              )}
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
