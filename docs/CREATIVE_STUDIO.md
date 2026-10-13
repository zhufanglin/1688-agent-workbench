# 电商创作台模块

入口：http://127.0.0.1:8131/#/creative-studio 。主导航位于 Agent 创作下方，Agent 聊天侧栏也有直接入口。

本机以模块页面内嵌兄弟目录 creative-studio 的 8142 服务，保留完整模板、技能、上传、审批和版本功能。使用原创作台 SQLite 和文件目录，不迁移或合并旧主项目的聊天及素材记录。主项目 start-agent-pilot.bat 会调用 creative-studio/start.ps1；已运行时复用服务，失败时主项目仍可启动。直接运行 Python 后端时，需另运行 creative-studio/启动工作台.cmd。

模块通过校验消息来源窗口和本机 origin 的就绪握手显示内容，无跨窗口生成指令、密钥或用户资料传递。10 秒未连接显示启动说明和重新连接按钮。保留独立窗口入口。现阶段仅本机集成，非远程部署方案。

验收（2026-09-13）：

- 两个导航测试通过；Vite 测试禁用依赖自动扫描和文件监听后，SSR 超时消失。
- 修正start.ps1为带BOM的UTF-8，兼容Windows PowerShell 5.1；8142重复启动复用、临时8144冷启动及目录HTTP200验证通过，临时服务已关闭。
- 主项目与独立创作台生产构建通过。
- creative-studio/tests/main-project.browser.mjs 六项通过：主导航位置、内嵌 25 模板、返回聊天再进入、刷新恢复、390px 无横向溢出、服务不可达及重试恢复。无页面异常，无付费模型调用。
- 截图及报告：creative-studio/verification/main-project-* 和 main-project.json。

2026-09-13 更新：用户要求入口直接跳转独立创作台。主导航及聊天入口现在在当前窗口打开 http://127.0.0.1:8142/，旧 /creative-studio 地址自动重定向。移除内嵌页与握手；创作台顶部增加返回主项目。蓝白配色复用主项目的 accent、border、muted 和 bg 值。导航2项、双构建及新版浏览器6项通过，无付费调用。本条覆盖此前内嵌方案。
