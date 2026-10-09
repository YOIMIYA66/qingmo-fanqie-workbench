# 青墨二次开发记录

维护者：YOIMIYA66。开发日期：2026-10-06 至 2026-10-09；本次公开源码整理日期：2026-10-09。

基于 MuMuAINovel `749186d40894b40b9fd0589791fec243d42e60c9`，保留上游 GPL v3 及 Git 历史。以下范围说明青墨的修改，不将上游既有能力计为原创。

## 修改的上游文件

| 文件 | 修改内容 |
| --- | --- |
| `backend/app/api/projects.py` | 项目删除时关联清理工作台队列状态 |
| `backend/app/main.py` | 注册工作台 API、恢复与关闭任务 |
| `backend/app/models/__init__.py` | 注册工作台、队列和连接数据模型 |
| `frontend/src/App.tsx` | 注册工作台路由 |
| `frontend/src/pages/ProjectList.tsx` | 新建番茄小说入口与项目跳转 |
| `frontend/src/pages/ProjectDetail.tsx` | 桌面和移动侧栏工作台入口 |
| `frontend/index.html` | 网页标题标识青墨及 MuMuAINovel 来源 |
| `.gitignore` | 允许提交工作台测试，排除私有数据、凭据及发布检查文件 |
| `.dockerignore` | 排除本地敏感数据；保留许可和来源文档 |
| `.github/workflows/docker-build.yml` | 继承的上游镜像推送仅在上游仓库运行 |
| `README.md` | 新增青墨首页；原文件原样保存为 `README_UPSTREAM.md` |

## 新增模块

- `backend/app/api/fanqie.py`、`models/fanqie.py`、`schemas/fanqie.py`：项目归属校验、状态版本、连接与工作台 API。
- `backend/app/services/fanqie_*.py`：素材与背景检索、讨论与生成、持久化队列、独立登录、主编辑器定位、提交意图、未知结果恢复、精修替换、分卷、定时与回读。
- SQLite / PostgreSQL 的 `20261006_fanqie_workbench.py` 迁移文件。
- `frontend/src/pages/FanqieWorkbench.tsx`、同名 CSS、`frontend/src/services/fanqieApi.ts`：工作台页面及类型化 API。
- `scripts/`、`启动番茄工作台.cmd`、工作台依赖清单、`backend/tests/fanqie/`：本机安装、启动与回归验证。
- `backend/app/vendor/fanqie_publisher/`：直接包含上游 MIT 适配器及其许可；非青墨原创，原文件保持不变。
- 本文件、使用指南、第三方来源说明和公开源码检查脚本。

## 提交与恢复设计

发布前固定目标作品、章节正文和排期。确认动作之前保存提交意图，之后保存平台回执；以原章节 ID 核对。未知写入不会盲目重试。原生改期只调整现有定时，不重新提交正文；页面的已识别功能介绍可以正常关闭，未知界面变化则停止。

当前为 Windows 本机、单进程工作台。界面覆盖主要创作和精修提交流程，灵活三章改期使用标准工作台 API。没有完整实现全自动文学终审、所有类型的读者评论分析、无人值守验证码处理或番茄官方接口接入。

## 验证范围

2026-10-09 公开前验证：`backend/tests/fanqie` 全套 **214 项通过**（56.90 秒）；前端 TypeScript / Vite 生产构建通过；改动的 5 个前端 TS/TSX 文件 ESLint 通过。保留上游已有的 Pydantic 弃用提示和大体积构建 chunk 提示。测试使用隔离数据，真实作品内容不作为测试夹具分发。

`scripts/check-public-source.py` 检查实际 Git 暂存区中的私有路径、常见令牌模式、原许可证及 MIT 适配器哈希。它不会输出令牌值，也不是完整的安全审计。公开流程另行核对本机已配置凭据和私有作品标识，后者不随仓库分发。

本机曾完成作者授权下的真实章节替换、分卷、完整正文回读和原生改期；这是特定账号、日期与页面状态的验证，不保证第三方服务未来兼容或作品通过签约。PostgreSQL 迁移提供源码，但没有连接 PostgreSQL 实例验收；Docker 的浏览器登录与发布流程未验收。
