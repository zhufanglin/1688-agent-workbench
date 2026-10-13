# 1688 专项 Agent 工作台 · 视觉规范

视觉基线来自 `C:\Users\30290\Desktop\电商部署\参考ui.jpg` 的 926×682 桌面界面；右侧视频人脸区域不参与视觉复刻。系统沿用白色侧栏、浅蓝灰工作区、低对比白色业务卡与单一钴蓝主色，形成紧凑而可信的业务控制台。

```css
:root {
  --bg: oklch(0.9735 0.0054 274.97);
  --surface: oklch(1 0 89.88);
  --fg: oklch(0.2678 0.0264 262.62);
  --muted: oklch(0.5844 0.0268 262.03);
  --border: oklch(0.9457 0.0128 266.70);
  --accent: oklch(0.5034 0.2000 266.30);
}
```

- 展示字体：`"Microsoft YaHei UI", "PingFang SC", sans-serif`
- 正文字体：`system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif`
- 等宽字体：`Consolas, "SFMono-Regular", monospace`

观察规则：

1. 桌面侧栏约占参考宽度的 20%，白色常驻；内容区使用浅蓝灰底和 24–30px 间距。
2. 标题短、黑、粗；辅助文字低饱和，不用装饰性字体。
3. 核心卡片为 14–20px 圆角、1px 冷灰边框与轻柔阴影；不使用厚重描边。
4. 钴蓝只承担选中、主操作、进度和关键图表；成功、警告、错误只用于状态语义。
5. 动效以 160–240ms 的位移与透明度为主，内容默认可见，失败时退化为静态布局。
