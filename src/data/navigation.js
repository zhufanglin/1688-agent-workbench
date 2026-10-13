export const sections = [
  { id: 'tasks', label: '任务中心', path: '/dashboard', routes: ['/dashboard','/tasks','/confirmations','/create'], tabs: [['/dashboard','任务看板'],['/tasks','任务记录'],['/confirmations','待确认']] },
  { id: 'creation', label: 'Agent 协作', path: '/agent', routes: ['/agent'], tabs: [['/agent','Agent 对话']] },
  { id: 'studio', label: '电商创作台', path: '/creative-studio', routes: ['/creative-studio'], tabs: [] },
  { id: 'products', label: '商品与上架', path: '/listing', routes: ['/listing'], tabs: [['/listing','上架准备']] },
  { id: 'sourcing', label: '同行采集', path: '/collector', routes: ['/collector'], tabs: [['/collector','同行采集']] },
  { id: 'files', label: '素材库', path: '/files', routes: ['/files'], tabs: [] },
  { id: 'settings', label: '设置', path: '/usage', routes: ['/usage','/audit'], tabs: [['/usage','用量分析'],['/audit','操作日志']] },
];
export const sectionFor = route => sections.find(section => section.routes.includes(route));
