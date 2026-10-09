# 青墨写作工作台

**面向番茄小说的 AI 创作与连载工具。** 自定义模型，讨论大纲，持续创作，审核修订，再通过自己的作者账号提交和安排连载。

[使用指南](FANQIE_WORKBENCH.md) · [来源与许可证](THIRD_PARTY_NOTICES.md) · [二次开发记录](MODIFICATIONS.md) · [GPL v3](LICENSE)

## 项目来源

青墨是 [MuMuAINovel](https://github.com/xiamuceer-j/MuMuAINovel) 的社区二次开发版本，由 [YOIMIYA66](https://github.com/YOIMIYA66) 维护，**不是从零开发，也不是番茄小说官方产品**。本仓库保留 GitHub fork 关系和上游 Git 历史。

| 项目 | 本项目使用的部分 | 许可与归属 |
| --- | --- | --- |
| [xiamuceer-j/MuMuAINovel](https://github.com/xiamuceer-j/MuMuAINovel) | 小说项目、模型配置、编辑器、角色与大纲管理、账号体系、FastAPI / React 基础 | GPL v3；版权归原作者及贡献者 |
| [rockbenben/fanqie-publisher](https://github.com/rockbenben/fanqie-publisher) | 固定版本的浏览器适配器，原文件保留在 `backend/app/vendor/fanqie_publisher/` | MIT；保留 rockbenben 版权声明与完整许可证 |
| 青墨新增扩展 | 工作台界面、素材与反馈流程、持久化任务队列、精修稿替换、分卷、原生定时及回读核验、Windows 启动脚本与测试 | 随衍生项目以 GPL v3 发布 |

上游基线为 [`749186d`](https://github.com/xiamuceer-j/MuMuAINovel/commit/749186d40894b40b9fd0589791fec243d42e60c9)。原版说明完整保留在 [README_UPSTREAM.md](README_UPSTREAM.md)，其中赞助、社群、发行版和服务承诺均属于上游，不代表青墨维护者。本仓库的问题请提交到[青墨 Issues](https://github.com/YOIMIYA66/qingmo-fanqie-workbench/issues)。

## 能做什么

- **自定义模型**：沿用 MuMu 的模型设置，填写自己的 API 地址、Key 和模型 ID；检索筛选、大纲讨论、写作和反馈建议使用该配置。
- **素材与大纲**：按选题查找书籍简介、题材和背景摘要，保存来源和采用理由；支持手动补充合法资料、讨论大纲、分批规划并确认章节。
- **持续创作**：以逐章摘要、相邻细纲、上一章结尾和连续性备忘录组织上下文；可暂停、恢复，先写本地或授权后连续提交。
- **番茄作者端**：手动登录自己的作者账号，选择自己的作品；以独立浏览器会话填写作者网页，保存章节 ID 和提交回执。
- **精修与连载**：替换原章节、复用草稿、分卷、使用番茄原生定时；回读标题、顺序、分卷、定时和可读取的完整正文。未知提交结果先核对，避免重复上传。
- **灵活改期 API**：按平台实际字数，连续三章合计不超过一万时安排三章，否则减少数量；每天北京时间 08:00。此能力当前通过工作台 API 使用，见[指南](FANQIE_WORKBENCH.md#已提交章节改期)。
- **读者反馈**：读取最近一批公开书评，生成可由作者采纳的建议。不是完整的章评、段评分析系统。

自动化不能替代作者审稿，也不保证平台签约、审核通过或作品热度。检索不提供整本他人小说下载；可访问的资料不等于获得改写、转载或商业使用授权。

## Windows 本地启动

准备 **PowerShell 7、Git、uv、Node.js 20.19+ 或 22.12+**。脚本使用 Python 3.12，第一次安装会下载依赖、Chromium 和上游所需的 ONNX 记忆模型。

```powershell
git clone https://github.com/YOIMIYA66/qingmo-fanqie-workbench.git
cd qingmo-fanqie-workbench
./scripts/setup-fanqie.ps1
./scripts/start-fanqie.ps1
```

打开 <http://127.0.0.1:8000>。首次配置时自行设置工作台用户名和密码，再在网页设置模型；工作台密码与番茄账号密码互不相同。后续也可双击 `启动番茄工作台.cmd`。

默认仅监听本机，使用单进程 SQLite。请先在番茄作者平台创建作品，再进入工作台登录并绑定。完整流程见[使用指南](FANQIE_WORKBENCH.md)。

上传期间需要后端运行；原生定时全部提交并核验后，发布由番茄执行，无需电脑持续开机。验证码、登录失效、页面变化、审核和限额仍可能需要人工处理。代码中的字数上限是保护策略，不能代替平台实时规则。

仓库中的 Docker 配置继承自上游，尚未验证本扩展的容器登录与浏览器发布流程；请使用上述 Windows 路径。继承的上游 Docker 推送工作流不会在本 fork 自动发布镜像。

## 数据与版权

仓库只包含程序、测试和文档，不包含维护者的小说、模型 Key、作者 Cookie、数据库、日志或会话密钥。新克隆不会继承任何账号。

本地数据主要在 `backend/.env`、`backend/data/`、`data/` 和 `backend/storage/`；番茄会话在数据库中加密，解密密钥由本机生成。请勿把备份、截图、网络抓包或含凭据的导出文件提交到 GitHub。阅读服务是第三方服务，检索词或书籍 ID 会发送给所配置的服务；模型请求发送给你选择的模型提供商。

发布本衍生程序须遵守 [GPL v3](LICENSE)，保留来源、版权、许可证和修改说明；随程序分发的 MIT 适配器继续保留自身许可。小说、提示词输入、检索材料、商标和平台服务条款不因程序开源而自动获得授权。详见[第三方来源说明](THIRD_PARTY_NOTICES.md)。

## 开发验证

```powershell
uv pip install --python .venv/Scripts/python.exe -r backend/requirements-fanqie-dev.txt
Push-Location backend
../.venv/Scripts/python.exe -m playwright install chromium
../.venv/Scripts/python.exe -m pytest tests/fanqie -q
Pop-Location
Push-Location frontend
npm ci --no-audit --no-fund
npm run build
Pop-Location
```

自动测试使用隔离数据库和模拟平台；浏览器回归使用本地 HTML，不登录或提交真实作品。发布前验证范围与已知限制记录在 [MODIFICATIONS.md](MODIFICATIONS.md)。

---

修改版本说明：2026-10-09，YOIMIYA66 将本首页改为青墨介绍，原上游 README 原样另存。原作者和第三方的版权及无担保条款均保留。
