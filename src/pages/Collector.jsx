import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle, CheckCircle2, Loader2, Play, RefreshCw, Search,
} from 'lucide-react';

import {
  PHASE_LABELS, STATUS_LABELS, collectorApi,
} from '../services/collectorApi.js';
import { EmptyState, PageHeader } from '../components/UI';
import { useApp } from '../state/AppState';

/**
 * 同行采集：发起 / 进度 / 结果。
 *
 * 三条界面上的口径，都是"不说清就会把人带偏"的：
 *
 * 1. **进度必须一直动。** 一次采集要几分钟。进度不动的时候，
 *    人会以为它卡住了、然后去点第二次 —— 所以后端有并发闸门，
 *    而这里要把"正在跑第几个词第几轮"直接写出来。
 * 2. **「完成」要说清完成的是什么。** 跨词合并后的商品数、档案多少行、
 *    有多少件没拿到详情 —— 只给一个"已完成"，人不知道拿到了什么。
 * 3. **「出现」不是排名。** 它来自推荐召回（实测位置不稳），
 *    所以表头与说明里都要写清，别让人当成销量榜。
 */

const POLL_MS = 1500;

/** 补录那几栏（后端的 `page_*`）在界面上的统一说法。
 *
 * ★ **空值不许显示成空白** —— 空白会被读成"这家没有起订量"。
 * 它们的真实含义是「**还没补录**」：这几栏官方接口两层都没有，
 * 要走**商品详情页**那条路，而那条路**需要人过一次滑块验证**。
 * 这跟报告里第 7 节是同一套口径（"要人过门"≠"永远拿不到"）。
 */
const PAGE_ROAD_NOTE = '来自商品详情页，需要人过一次滑块验证才有；显示「未补录」不代表这家没有';

const NOT_FETCHED = (
  <span className="collector-muted" title={PAGE_ROAD_NOTE}>未补录</span>
);

/** 价格档位。后端把 `page_sku_range_json` 解成了数组 ——
 * ⚠️ **空的时候是 `{}` 而不是 `[]`**（`_row_to_dict()` 对所有 JSON 列的行为），
 * 所以这里必须按"数组"判断，别直接 `.length`。
 *
 * ★ 平台这个字段叫「SKU 价格档位」，**不保证是"买多更便宜"的阶梯**。实测两种形态都有：
 *   - `1 件 ¥2.05 / 500 件 ¥2.00` → 真阶梯；
 *   - `1 件 ¥4.40 / 1 件 ¥26.00` → **起订量相同**，更像是不同规格各自的价。
 * 后一种如果照字面写成"阶梯价"，读的人会以为"买多少都是这两档"。
 * 所以**起订量全相同时把这一点写出来**（原样显示，只点破形态，不替它下结论）。
 */
function formatSkuRange(raw) {
  const list = Array.isArray(raw) ? raw : [];
  if (!list.length) return null;
  const sameBegin = new Set(list.map((row) => String(row.beginAmount))).size === 1;
  const head = list.slice(0, 2)
    .map((row) => (
      sameBegin
        ? `¥${row.price ?? '?'}`
        : `${row.beginAmount ?? '?'} 件 ¥${row.price ?? '?'}`
    ))
    .join(' / ');
  const tail = list.length > 2 ? ` 等 ${list.length} 档` : '';
  return sameBegin
    ? `${head}（均 ${list[0].beginAmount ?? '?'} 件起）${tail}`
    : `${head}${tail}`;
}

/** 这批档案**有没有补录过**页面路那几栏。
 *
 * 拿来决定要不要在表格上方放一句总说明 ——
 * 整列都是「未补录」时，一句总说明比每一格重复一遍有用得多。
 */
function pageFactsFilled(items) {
  return (items || []).some((row) => (
    row.page_begin_num != null
    || row.page_delivery_text
    || row.page_main_img_count != null
  ));
}

function StatusPill({ status }) {
  const meta = STATUS_LABELS[status] || { label: status, tone: 'muted' };
  return <span className={`collector-pill tone-${meta.tone}`}>{meta.label}</span>;
}

function ProgressBar({ run }) {
  const percent = typeof run.percent === 'number' ? Math.max(0, Math.min(100, run.percent)) : 0;
  return (
    <div className="collector-progress" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
      <i style={{ width: `${percent}%` }} />
    </div>
  );
}

function phaseText(run) {
  if (!run.phase) return STATUS_LABELS[run.status]?.label || run.status;
  return PHASE_LABELS[run.phase] || run.phase;
}

export default function Collector() {
  const { toast } = useApp();
  const [packs, setPacks] = useState([]);
  const [industry, setIndustry] = useState('');
  const [tier, setTier] = useState(1);
  const [rounds, setRounds] = useState(3);
  const [starting, setStarting] = useState(false);
  const [budget, setBudget] = useState(12);
  const [refreshing, setRefreshing] = useState(false);
  const [receipt, setReceipt] = useState(null);

  const [run, setRun] = useState(null);
  const [history, setHistory] = useState([]);
  const [offers, setOffers] = useState(null);
  const [stats, setStats] = useState(null);
  const [query, setQuery] = useState('');
  const [multiOnly, setMultiOnly] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [browserLaunch, setBrowserLaunch] = useState({ busy: false, note: '', error: '' });

  const pollRef = useRef(null);

  const selectedPack = useMemo(
    () => packs.find((pack) => pack.slug === industry) || null,
    [packs, industry],
  );
  const wordCount = selectedPack?.words_by_tier?.[String(tier)] ?? 0;

  // ---- 行业包：下拉框的选项来自后端，页面上不写死 slug
  useEffect(() => {
    let active = true;
    collectorApi.listPacks()
      .then((data) => {
        if (!active) return;
        const usable = (data.items || []).filter((item) => !item.error);
        setPacks(usable);
        if (usable.length && !industry) setIndustry(usable[0].slug);
        if (data.items?.some((item) => item.error)) {
          setLoadError('有行业包读不出来（缺 category_prefixes 之类），发起前先看一眼服务端日志。');
        }
      })
      .catch((error) => { if (active) setLoadError(error.message); });
    return () => { active = false; };
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const loadResults = useCallback(async (slug) => {
    try {
      const [list, overview] = await Promise.all([
        collectorApi.listOffers({ industry: slug, order_by: 'word_count', page_size: 50 }),
        collectorApi.getStats(slug),
      ]);
      setOffers(list);
      setStats(overview);
      setLoadError('');
    } catch (error) {
      // **档案不存在不是错误**：还没采过就是空的。这里只提示，不报错到脸上。
      setOffers(null);
      setStats(null);
      if (error.status !== 404) setLoadError(error.message);
    }
  }, []);

  const loadHistory = useCallback(async () => {
    try {
      const data = await collectorApi.listRuns(10);
      setHistory(data.items || []);
    } catch { /* 历史加载失败不影响主流程 */ }
  }, []);

  useEffect(() => {
    if (industry) loadResults(industry);
    loadHistory();
  }, [industry, loadResults, loadHistory]);

  // ---- 轮询进度：只在"活着"的运行上轮询，跑完就停
  useEffect(() => {
    if (!run || !['queued', 'running'].includes(run.status)) {
      if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
      return undefined;
    }
    pollRef.current = setInterval(async () => {
      try {
        const latest = await collectorApi.getRun(run.run_id);
        setRun(latest);
        if (!['queued', 'running'].includes(latest.status)) {
          clearInterval(pollRef.current);
          pollRef.current = null;
          loadHistory();
          if (industry) loadResults(industry);
        }
      } catch {
        // 单次轮询失败就让它下一轮再试 —— 别因为一次网络抖动把进度条停死
      }
    }, POLL_MS);
    return () => { if (pollRef.current) clearInterval(pollRef.current); };
  }, [run, industry, loadResults, loadHistory]);

  const start = async () => {
    setStarting(true);
    try {
      const created = await collectorApi.startRun({ industry, tier, rounds });
      setRun(created);
      toast('采集已发起');
    } catch (error) {
      if (error.code === 'already_running') {
        // 409 里带着"哪一条在跑" —— 直接接管那一条的进度，别让人自己去找
        const existing = error.details?.run;
        if (existing) {
          setRun(existing);
          toast('已经有一次采集在跑，已切到它的进度');
        } else {
          toast(error.message);
        }
      } else {
        toast(error.message);
      }
    } finally {
      setStarting(false);
    }
  };

  /** 刷新最久没看的几条详情（1.10）。**不是长任务** —— 十几条一两秒就回来。 */
  const refresh = async () => {
    setRefreshing(true);
    try {
      const receipt = await collectorApi.refreshDetails({ industry, budget });
      setReceipt(receipt);
      if (receipt.arrived) {
        toast(receipt.changed_rows
          ? `刷新 ${receipt.arrived} 条，其中 ${receipt.changed_rows} 条有变化`
          : `刷新 ${receipt.arrived} 条，都没有变化`);
      } else {
        toast('这次没取到详情，它们还留在队列里');
      }
      loadResults(industry);
      loadHistory();
    } catch (error) {
      toast(error.message);
    } finally {
      setRefreshing(false);
    }
  };

  /** 一键启动补录用的专用浏览器。后端幂等：浏览器活着就直接复用，
   * 不会开出第二个实例（两个实例抢同一个 profile 会弄坏登录态）。
   *
   * 为什么放在「这四栏」的说明旁边：四栏走页面路，浏览器没起时整个补录动不了
   * —— 与其让人对着「连不上」去翻启动脚本，不如当场给一个能点的按钮。
   *
   * **note 原样显示，不去猜它的关键词**：它是后端判据层的结论
   * （下一步扫码 / 过滑块 / 直接补录），前端一旦按文案 if/else，
   * 哪天文案一改就静默失效。
   */
  const launchBrowser = async () => {
    setBrowserLaunch((s) => ({ ...s, busy: true, error: '' }));
    try {
      const result = await collectorApi.launchBrowser();
      setBrowserLaunch({ busy: false, note: result.note || '浏览器已就绪。', error: '' });
    } catch (error) {
      setBrowserLaunch((s) => ({ ...s, busy: false, note: '', error: error.message }));
    }
  };

  const shown = useMemo(() => {
    const items = offers?.items || [];
    const needle = query.trim().toLowerCase();
    return items.filter((item) => {
      if (multiOnly && (item.word_count || 0) < 2) return false;
      if (!needle) return true;
      return [item.title, item.shop_company, item.shop_name, item.category_path, item.offer_id]
        .filter(Boolean).some((text) => String(text).toLowerCase().includes(needle));
    });
  }, [offers, query, multiOnly]);

  const alive = run && ['queued', 'running'].includes(run.status);

  return (
    <div>
      <PageHeader
        eyebrow="同行采集"
        title="同行采集"
        description="按行业包里的关键词，从 1688 官方数据接口采集同行的在售商品，落成可反复查的档案，并导出一份给人看的报告。"
        actions={(
          <button className="primary-button" onClick={start} disabled={starting || alive || !industry} data-od-id="collector-start">
            {starting || alive ? <Loader2 size={17} className="spin" /> : <Play size={17} />}
            {alive ? '正在采集…' : '发起采集'}
          </button>
        )}
      />

      {loadError ? (
        <div className="collector-warning"><AlertTriangle size={16} />{loadError}</div>
      ) : null}

      <div className="workspace-grid">
        {/* ---------------------------------------------------- 发起 */}
        <section className="panel collector-launch">
          <div className="panel-heading"><div><span>发起</span><h2>采集什么</h2></div></div>
          <div className="collector-form">
            <label>
              <span>行业包</span>
              <select value={industry} onChange={(event) => setIndustry(event.target.value)}>
                {packs.map((pack) => (
                  <option key={pack.slug} value={pack.slug}>{pack.display_name}</option>
                ))}
              </select>
            </label>
            <label>
              <span>关键词档位</span>
              <select value={tier} onChange={(event) => setTier(Number(event.target.value))}>
                {[1, 2, 3].map((value) => (
                  <option key={value} value={value}>
                    tier ≤ {value}（{selectedPack?.words_by_tier?.[String(value)] ?? 0} 个词）
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>每个词跑几轮</span>
              <select value={rounds} onChange={(event) => setRounds(Number(event.target.value))}>
                {[1, 2, 3, 5].map((value) => <option key={value} value={value}>{value} 轮</option>)}
              </select>
            </label>
          </div>
          <p className="collector-hint">
            将跑 <b>{wordCount} 个词 × {rounds} 轮</b>，再按商品号取一次详情。
            每轮之间有间隔（不给对方添瞬时压力），所以 <b>要几分钟</b>。
            同一个时间只能跑一个 —— 重复发起会被挡住，而不是排队等。
          </p>
          <p className="collector-hint">
            关键词来自行业包（<code>{industry || '—'}</code>
            {selectedPack ? ` v${selectedPack.version}` : ''}），
            类目过滤前缀也从那里读 —— 页面上不另设一份，免得两边不一致。
          </p>

          <div className="collector-refresh">
            <div className="panel-heading" style={{ padding: 0, marginBottom: 8 }}>
              <div><span>增量</span><h2>刷新最旧的几条详情</h2></div>
            </div>
            <div className="collector-refresh-row">
              <select value={budget} onChange={(event) => setBudget(Number(event.target.value))}>
                {[6, 12, 25].map((value) => <option key={value} value={value}>这次最多 {value} 条</option>)}
              </select>
              <button className="primary-button" onClick={refresh}
                      disabled={refreshing || alive || !industry} data-od-id="collector-refresh">
                {refreshing ? <Loader2 size={16} className="spin" /> : <RefreshCw size={16} />}
                {refreshing ? '正在刷新…' : '刷新详情'}
              </button>
            </div>
            <p className="collector-hint">
              只取<b>最久没看过</b>的那几条，不重跑搜索、不整份重取 ——
              所以<b>耗时和档案里有多少条无关</b>。跑够几次会把所有条轮一遍。
            </p>
            {receipt ? (
              <div className="collector-result">
                <p>
                  <CheckCircle2 size={15} />
                  这次取 <b>{receipt.arrived}</b> 条
                  {receipt.changed_rows ? `　·　其中 ${receipt.changed_rows} 条有变化` : '　·　都没有变化'}
                  {receipt.first_detail ? `　·　${receipt.first_detail} 条是首次补上详情` : ''}
                </p>
                <p className="collector-note">
                  <AlertTriangle size={14} />
                  <b>还有 {receipt.deferred} 条这次没轮到</b>
                  —— 数据没坏，只是还没轮到（下次先取最久没看的）。
                  {receipt.oldest_fetched_at
                    ? `　最旧的一条是 ${receipt.oldest_fetched_at.replace('T', ' ')} 看的。`
                    : ''}
                </p>
                <p className="collector-hint" style={{ margin: 0 }}>{receipt.caveat}</p>
              </div>
            ) : null}
          </div>
        </section>

        {/* ---------------------------------------------------- 进度 */}
        <section className="panel span-2 collector-progress-panel">
          <div className="panel-heading">
            <div><span>进度</span><h2>{run ? phaseText(run) : '还没有发起过'}</h2></div>
            {run ? <StatusPill status={run.status} /> : null}
          </div>

          {!run ? (
            <EmptyState title="左边选好参数，点「发起采集」" description="采集要几分钟，进度会在这里一直动。" />
          ) : (
            <>
              <ProgressBar run={run} />
              <div className="collector-message">
                <b>{run.message || '—'}</b>
                {typeof run.percent === 'number' ? <span>{run.percent}%</span> : null}
              </div>

              {run.status === 'failed' || run.status === 'interrupted' ? (
                <div className="collector-warning">
                  <AlertTriangle size={16} />
                  <span>{run.error || '没跑完'}</span>
                </div>
              ) : null}

              {run.status === 'done' ? (
                <div className="collector-result">
                  <p>
                    <CheckCircle2 size={16} />
                    跨词合并 <b>{run.rows_in_batch}</b> 个商品　·　
                    档案 <b>{run.rows_in_archive}</b> 行　·　
                    结果文件 <code>{run.batch_json?.split(/[\\/]/).pop() || '—'}</code>
                  </p>
                  {run.detail_note ? (
                    <p className="collector-note">{run.detail_note}</p>
                  ) : null}
                  {(run.notes || []).map((note, index) => (
                    <p className="collector-note" key={index}>⚠️ {note}</p>
                  ))}
                  <p className="collector-hint">
                    报告是<b>自包含 HTML</b>（不引外部资源），文件在
                    <code>{run.batch_html}</code> —— 直接双击打开就能给人看。
                  </p>
                </div>
              ) : null}
            </>
          )}

          {history.length ? (
            <div className="collector-history">
              <div className="collector-history-head">
                <span>最近运行</span>
                <button className="text-button" onClick={loadHistory}><RefreshCw size={14} />刷新</button>
              </div>
              <ul>
                {history.map((item) => (
                  <li key={item.run_id}>
                    <button
                      className="text-button"
                      onClick={() => setRun(item)}
                      title="看这一次的详情"
                    >
                      {item.created_at}　{item.industry}　tier{item.tier}·{item.rounds}轮
                    </button>
                    <StatusPill status={item.status} />
                    <span className="collector-history-msg">{item.message}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      </div>

      {/* ---------------------------------------------------- 结果 */}
      <section className="panel" style={{ marginTop: 14 }}>
        <div className="panel-heading">
          <div>
            <span>结果</span>
            <h2>
              同行档案
              {stats ? `　${stats.total} 条` : ''}
              {stats?.coverage ? `　·　有店铺信息 ${stats.coverage['有店铺全名']} 条` : ''}
            </h2>
          </div>
          <div className="collector-tools">
            <div className="search-box"><Search size={17} />
              <input value={query} onChange={(event) => setQuery(event.target.value)}
                     placeholder="搜标题 / 店铺 / 类目" />
            </div>
            <label className="collector-check">
              <input type="checkbox" checked={multiOnly}
                     onChange={(event) => setMultiOnly(event.target.checked)} />
              只看多词抽中的
            </label>
          </div>
        </div>

        {!offers?.items?.length ? (
          <EmptyState
            title="这个行业包还没有档案"
            description="先在上面发起一次采集。档案是采集的产物 —— 没有它不代表采不到，只是还没跑过。"
          />
        ) : (
          <>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>出现</th><th>商品</th><th>店铺</th>
                    <th>列表价</th><th>详情价</th><th>近 30 天</th>
                    <th>好评率</th><th>类目</th>
                    <th title={PAGE_ROAD_NOTE}>起订量</th>
                    <th title={`${PAGE_ROAD_NOTE}。平台给的是「价格档位」，不保证是"买多更便宜"的阶梯 —— 起订量相同的那些是不同规格各自的价`}>价格档位</th>
                    <th title={PAGE_ROAD_NOTE}>主图 / 详情图</th>
                    <th title={PAGE_ROAD_NOTE}>发货</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((item) => (
                    <tr key={item.offer_id}>
                      <td>
                        {item.word_count >= 2
                          ? <span className="collector-pill tone-ok">{item.word_count} 个词</span>
                          : <span className="collector-pill tone-muted">1 个词</span>}
                      </td>
                      <td className="collector-title-cell">
                        <a href={item.url} target="_blank" rel="noopener noreferrer">{item.title}</a>
                        <small>商品号 {item.offer_id}</small>
                      </td>
                      <td>
                        {item.shop_company || <span className="collector-muted">（详情里没给商家名）</span>}
                        {item.founded_year
                          ? <small>{item.founded_year} 年成立 · {item.shop_city}</small>
                          : <small>成立年份未提供</small>}
                      </td>
                      <td>¥{item.price_list || '—'}</td>
                      <td>
                        {item.price_detail_value != null && item.price_list_value != null
                          && Math.abs(item.price_detail_value - item.price_list_value) > 0.005
                          ? <span className="collector-price-diff">¥{item.price_detail}</span>
                          : (item.price_detail || '—')}
                      </td>
                      <td>{item.sales_30d_raw || '—'}</td>
                      <td>{item.good_rate == null ? '—' : `${(item.good_rate * 100).toFixed(1)}%`}</td>
                      <td className="collector-cat">{item.category_path || '—'}</td>
                      {/* 下面四栏来自「详情页补录」（页面路），不是官方接口 ——
                          空值一律显式写「未补录」，不留白。 */}
                      <td>
                        {item.page_begin_num != null ? (
                          <>
                            {item.page_begin_num} 件起
                            {item.page_support_mix === 1 && (
                              <small>
                                可混批{item.page_mix_amount ? `（满 ¥${item.page_mix_amount}）` : ''}
                              </small>
                            )}
                          </>
                        ) : NOT_FETCHED}
                      </td>
                      <td>{formatSkuRange(item.page_sku_range_json) || NOT_FETCHED}</td>
                      <td>
                        {item.page_main_img_count != null
                          ? `${item.page_main_img_count} / ${item.page_detail_img_count ?? '—'}`
                          : NOT_FETCHED}
                      </td>
                      <td>
                        {item.page_delivery_text ? (
                          <>
                            {item.page_delivery_text}
                            {item.page_delivery_location && <small>{item.page_delivery_location}</small>}
                          </>
                        ) : NOT_FETCHED}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="table-footer">
              <span>显示 {shown.length} / {offers.items.length} 条（本批）</span>
              <span className="collector-hint">
                「出现」= 被几个关键词抽中（绿色 = 多个），<b>不是销量排名</b>；
                带 <code>+</code>/<code>&lt;</code> 的成交是<b>约数</b>，原样显示。
              </span>
              <span className="collector-hint">
                右边四栏（起订量 / 价格档位 / 图数 / 发货）来自<b>商品详情页</b> ——
                官方接口两层都没有这几栏，要走<b>详情页补录</b>，
                而那一步<b>需要人过一次滑块验证</b>。
                {pageFactsFilled(offers.items)
                  ? ' 这批补录过。'
                  : <> <b>这批还没补录过</b>，所以整列写着「未补录」——
                    <b>它不是"这家没有"，是"我们还没去取"</b>。</>}
              </span>
              <span className="collector-browser-launch">
                <button
                  className="text-button"
                  onClick={launchBrowser}
                  disabled={browserLaunch.busy}
                  title="补录要用的专用浏览器（独立配置、独立登录态）。已在运行就直接复用，不会开出第二个。"
                  data-od-id="collector-browser-launch"
                >
                  {browserLaunch.busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />}
                  启动补录浏览器
                </button>
                {browserLaunch.note && <span className="collector-hint">{browserLaunch.note}</span>}
                {browserLaunch.error && (
                  <span className="collector-hint" style={{ color: '#a32d2d' }}>{browserLaunch.error}</span>
                )}
              </span>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
