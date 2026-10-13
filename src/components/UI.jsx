/**
 * 通用 UI 组件（阶段4 从单文件 UI.jsx 拆分而来，目录收敛为 components/ui/）。
 * 本文件保留为兼容出口：既有代码 `from '../components/UI'` 的导入无需改动；
 * 新代码请直接从 `components/ui` 引入。
 * 已随演示页下线而移除的死组件：SortButton、LoadingButton、DemoDataBanner、
 * FileTypeIcon、CheckItem（原文保留在 git 历史与 _archive-stage0-20261008/）。
 */
export { PageHeader } from './ui/PageHeader';
export { StatusBadge } from './ui/StatusBadge';
export { Modal } from './ui/Modal';
export { ToastStack } from './ui/ToastStack';
export { SkeletonRows, EmptyState, ErrorState, RiskNotice } from './ui/States';
export { Tabs, Pagination } from './ui/Tabs';
export { useSortedRows } from './ui/useSortedRows';
