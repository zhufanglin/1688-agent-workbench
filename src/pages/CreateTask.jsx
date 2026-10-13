import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, CalendarClock, Check, CheckCircle2, Factory, FileUp, Info, LoaderCircle, RotateCcw, ShoppingCart, Trash2, X } from 'lucide-react';
import { PageHeader, RiskNotice } from '../components/UI';
import { useApp } from '../state/AppState';
import { ACCEPTED_UPLOAD_TYPES, createUploadEntry, failUpload, retryUpload, updateUploadProgress } from '../data/uploadModel';
import { uploadFile } from '../services/uploadAdapter';
import { apiClient } from '../services/apiClient';

const taskTypes = {
  manufacturing: ['商品资料整理', '1688 商品上架准备', '标题属性优化', '询盘整理', '店铺经营诊断'],
  sourcing: ['1688 选品', '供应商搜索', '价格与起订量比较', '采购资料整理', '商品素材生成'],
};

const buildAgentPrompt = ({ scene, type, name, goal, fileNames }) => {
  const sceneLabel = scene === 'manufacturing' ? '制造业企业' : '电商公司';
  const parts = [
    `业务场景：${sceneLabel}`,
    type ? `期望业务类型：${type}` : '',
    `任务名称：${name.trim()}`,
    `任务目标：${goal.trim()}`,
  ];
  if (fileNames.length) parts.push(`已上传的输入资料文件（必要时请打开使用）：${fileNames.join('、')}`);
  parts.push('请规划并推进该任务。如关键资料不足或需要人工确认，先向我澄清并等待补充，不要虚构业务数据。');
  return parts.filter(Boolean).join('\n');
};

export default function CreateTask() {
  const { toast } = useApp();
  const inputRef = useRef(null);
  const uploadJobsRef = useRef(new Map());
  const [scene, setScene] = useState('manufacturing');
  const [name, setName] = useState('');
  const [type, setType] = useState(taskTypes.manufacturing[0]);
  const [goal, setGoal] = useState('');
  const [uploads, setUploads] = useState([]);
  const [errors, setErrors] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const currentTypes = useMemo(() => taskTypes[scene], [scene]);
  const readyFiles = uploads.filter((item) => item.status === 'success');
  const uploadingCount = uploads.filter((item) => item.status === 'uploading').length;

  useEffect(() => () => {
    uploadJobsRef.current.forEach((job) => job.cancel());
    uploadJobsRef.current.clear();
  }, []);

  const changeScene = (next) => { setScene(next); setType(taskTypes[next][0]); };
  const patchUpload = (id, update) => setUploads((items) => items.map((item) => (item.id === id ? update(item) : item)));
  const startUpload = (entry) => {
    const job = uploadFile(entry.file, { onProgress: (progress) => patchUpload(entry.id, (item) => updateUploadProgress(item, Math.min(progress, 99))) });
    uploadJobsRef.current.set(entry.id, job);
    job.promise
      .then((serverFile) => patchUpload(entry.id, (item) => ({ ...updateUploadProgress(item, 100), serverFile })))
      .catch((error) => {
        if (error.name === 'AbortError') patchUpload(entry.id, (item) => ({ ...item, status: 'cancelled', progress: 0, error: '上传已取消，可重新上传。', retryable: true }));
        else patchUpload(entry.id, (item) => failUpload(item, error.message, { code: error.code, retryable: error.retryable }));
      })
      .finally(() => uploadJobsRef.current.delete(entry.id));
  };
  const addFiles = (list) => {
    const entries = Array.from(list).map((file) => createUploadEntry(file));
    setUploads((items) => [...items, ...entries]);
    entries.filter((item) => item.status === 'uploading').forEach(startUpload);
  };
  const cancelUpload = (entry) => uploadJobsRef.current.get(entry.id)?.cancel();
  const retryFile = (entry) => {
    const next = retryUpload(entry);
    patchUpload(entry.id, () => next);
    startUpload(next);
  };
  const removeFile = (entry) => {
    uploadJobsRef.current.get(entry.id)?.cancel();
    uploadJobsRef.current.delete(entry.id);
    setUploads((items) => items.filter((item) => item.id !== entry.id));
    if (entry.serverFile?.id) apiClient.deleteFile(entry.serverFile.id).catch(() => {});
  };
  const submit = async (event) => {
    event.preventDefault();
    const nextErrors = { ...(name.trim() ? {} : { name: '请填写任务名称' }), ...(goal.trim() ? {} : { goal: '请说明本次任务目标' }) };
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length) return;
    setSubmitting(true);
    let conversation = null;
    try {
      const fileNames = readyFiles.map((item) => item.name);
      conversation = await apiClient.createConversation({
        title: name.trim().slice(0, 240),
        model_mode: 'manual-glm',
      });
      if (!conversation?.id) throw new Error('后端未能创建 Agent 会话');
      await apiClient.sendAgentMessage(conversation.id, {
        content: buildAgentPrompt({ scene, type, name, goal, fileNames }),
        file_ids: readyFiles.map((item) => item.serverFile.id),
        model_mode: 'manual-glm',
        reasoning_effort: 'low',
      });
      toast('已创建会话并交给 1688 专项 Agent');
    } catch (submitError) {
      toast(submitError.message || '创建失败，请稍后重试');
    } finally {
      if (conversation?.id) window.location.hash = `/agent?conversation=${encodeURIComponent(conversation.id)}`;
      else setSubmitting(false);
    }
  };

  return (
    <div>
      <PageHeader eyebrow="任务编排" title="创建 Agent 任务" description="明确业务场景、输入资料与目标，创建后交给 1688 专项 Agent 编排执行。" />
      <form className="create-layout" onSubmit={submit} data-od-id="create-task-form">
        <div className="form-main panel">
          <section className="form-section">
            <div className="form-section-title"><span>1</span><div><h2>选择业务场景</h2><p>两个场景使用不同的数据模板与执行流程。</p></div></div>
            <div className="scene-cards">
              <button type="button" className={scene === 'manufacturing' ? 'selected' : ''} onClick={() => changeScene('manufacturing')} data-od-id="scene-manufacturing"><Factory size={23} /><div><strong>制造业企业</strong><p>商品资料、上架准备、询盘与店铺经营</p></div>{scene === 'manufacturing' ? <Check size={17} /> : null}</button>
              <button type="button" className={scene === 'sourcing' ? 'selected' : ''} onClick={() => changeScene('sourcing')} data-od-id="scene-sourcing"><ShoppingCart size={23} /><div><strong>电商公司</strong><p>选品、供应商比较、采购资料与商品素材</p></div>{scene === 'sourcing' ? <Check size={17} /> : null}</button>
            </div>
          </section>

          <section className="form-section">
            <div className="form-section-title"><span>2</span><div><h2>填写任务信息</h2><p>任务描述越具体，字段准备结果越容易审核。</p></div></div>
            <div className="field-grid">
              <label className="field span-2"><span>任务名称 <em>必填</em></span><input className={errors.name ? 'invalid' : ''} value={name} onChange={(event) => setName(event.target.value)} placeholder={scene === 'manufacturing' ? '例如：秋季工装外套上架准备' : '例如：保温杯供应商比价'} />{errors.name ? <small className="field-error">{errors.name}</small> : null}</label>
              <label className="field"><span>任务类型</span><select value={type} onChange={(event) => setType(event.target.value)}>{currentTypes.map((item) => <option key={item}>{item}</option>)}</select></label>
              <label className="field"><span>执行入口</span><input value="1688 专项 Agent（后端自动编排）" readOnly aria-readonly="true" title="任务将由 1688 专项 Agent 会话真实执行" /></label>
              <label className="field span-2"><span>任务目标 <em>必填</em></span><textarea className={errors.goal ? 'invalid' : ''} value={goal} onChange={(event) => setGoal(event.target.value)} placeholder="说明目标商品、范围、期望输出和不能自动执行的动作…" rows="4" />{errors.goal ? <small className="field-error">{errors.goal}</small> : <small>请勿填写密码、Cookie、Token 或其他敏感凭据。</small>}</label>
            </div>
          </section>

          <section className="form-section">
            <div className="form-section-title"><span>3</span><div><h2>上传输入资料</h2><p>文件会上传到本机后端，并再次校验大小、格式、MIME 与文件签名。</p></div></div>
            <input ref={inputRef} type="file" multiple hidden accept={ACCEPTED_UPLOAD_TYPES} onChange={(event) => { addFiles(event.target.files); event.target.value = ''; }} />
            <button type="button" className="upload-zone" onClick={() => inputRef.current?.click()} onDragOver={(event) => event.preventDefault()} onDrop={(event) => { event.preventDefault(); addFiles(event.dataTransfer.files); }} data-od-id="task-file-upload"><FileUp size={25} /><strong>点击或拖入任务资料</strong><span>XLSX、XLS、CSV、PDF、DOCX、ZIP、PNG、JPG、WebP · 单文件不超过 50 MB</span></button>
            {uploads.length ? <div className="upload-list" aria-live="polite">{uploads.map((entry) => <div key={entry.id} className={`upload-item is-${entry.status}`}><span className="file-mini-icon">{entry.extension?.toUpperCase() || '?'}</span><div className="upload-copy"><div className="upload-name-row"><strong>{entry.name}</strong><small>{entry.size >= 1024 * 1024 ? `${(entry.size / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(entry.size / 1024))} KB`}</small></div>{entry.status === 'uploading' ? <><div className="upload-progress" role="progressbar" aria-label={`${entry.name} 上传进度`} aria-valuenow={entry.progress} aria-valuemin="0" aria-valuemax="100"><span style={{ width: `${entry.progress}%` }} /></div><small className="upload-status"><LoaderCircle className="spin" size={13} />正在上传 {entry.progress}%</small></> : entry.status === 'success' ? <small className="upload-status success"><CheckCircle2 size={13} />已上传并通过服务端校验</small> : <small className="upload-status error"><AlertCircle size={13} />{entry.error}</small>}</div><div className="upload-actions">{entry.status === 'uploading' ? <button type="button" className="icon-button" aria-label={`取消 ${entry.name}`} title="取消上传" onClick={() => cancelUpload(entry)}><X size={17} /></button> : entry.retryable ? <button type="button" className="icon-button" aria-label={`重试 ${entry.name}`} title="重试上传" onClick={() => retryFile(entry)}><RotateCcw size={17} /></button> : null}<button type="button" className="icon-button danger" aria-label={`删除 ${entry.name}`} title="删除文件" onClick={() => removeFile(entry)}><Trash2 size={17} /></button></div></div>)}</div> : null}
          </section>

        </div>

        <aside className="create-summary panel" data-od-id="task-summary">
          <div className="summary-title"><CalendarClock size={20} /><div><strong>任务摘要</strong><span>创建前最后检查</span></div></div>
          <dl><div><dt>业务场景</dt><dd>{scene === 'manufacturing' ? '制造业企业' : '电商公司'}</dd></div><div><dt>任务类型</dt><dd>{type}</dd></div><div><dt>执行入口</dt><dd>1688 专项 Agent</dd></div><div><dt>输入资料</dt><dd>{uploads.length ? `${readyFiles.length} 个已就绪${uploadingCount ? ` · ${uploadingCount} 个处理中` : ''}` : '暂未上传'}</dd></div><div><dt>执行方式</dt><dd>创建后交给 Agent 编排</dd></div></dl>
          <RiskNotice>保存、提交、商品发布、联系供应商、采购单、充值和预算调整等动作会在执行前进入人工确认中心。</RiskNotice>
          <button className="primary-button full" disabled={submitting || uploadingCount > 0}>{submitting ? '正在创建并交给 Agent…' : uploadingCount ? '等待文件上传完成…' : '创建 Agent 任务'}</button>
          <p className="summary-footnote"><Info size={14} />提交后不会直接修改 1688 店铺或产生费用，编排过程与人工确认均可在 Agent 工作台跟踪。</p>
        </aside>
      </form>
    </div>
  );
}
