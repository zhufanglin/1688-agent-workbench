import React from 'react';
import { PageHeader } from '../components/UI';
import ListingTaskDrafts from '../components/ListingTaskDrafts';
import './listing-workspace.css';

/**
 * 商品上架工作台 —— 只保留真实功能（ListingTaskDrafts：后端资料任务 + 受控执行器）。
 * 原先内嵌的演示批次表格 / 八步流程弹窗已于 2026-10-08（阶段1 真/演分离）摘除，
 * 演示内容保留在 git 历史与 ../_archive-stage0-20261008/ 中，可随时恢复。
 */
export default function ListingPreparation() {
  return (
    <div className="listing-workspace-page" data-od-id="listing-preparation-page">
      <PageHeader
        eyebrow="商品与上架"
        title="商品上架工作台"
        description="上传商品资料，核对字段，再将确认后的内容写入店铺草稿。"
        actions={<button className="primary-button" onClick={()=>{const button=document.getElementById('listing-upload-toggle');if(button?.getAttribute('aria-expanded')==='false')button.click();document.getElementById('listing-upload')?.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'});}}>上传商品资料</button>}
      />
      <ListingTaskDrafts />
    </div>
  );
}
