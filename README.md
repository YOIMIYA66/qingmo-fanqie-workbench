<div align="center">

<img src="images/qingmo-icon.svg" alt="青墨写作工作台" width="80" height="80" />

# 青墨写作工作台

**面向番茄小说的本地 AI 创作与连载工作台。**

把选题研究、素材库、大纲讨论、逐章创作、精修稿替换与番茄原生定时放进同一个本地工作台——作者掌控故事取舍与终稿审核，工作台负责上下文组织、持久化队列与提交回读核验。

[![License: GPL v3](https://img.shields.io/badge/License-GPL%20v3-3b82f6?style=flat-square)](LICENSE)
[![Python 3.12 · FastAPI](https://img.shields.io/badge/Backend-Python%203.12%20%C2%B7%20FastAPI-059669?style=flat-square)](FANQIE_WORKBENCH.md)
[![React · TypeScript](https://img.shields.io/badge/Frontend-React%20%C2%B7%20TypeScript-1f232b?style=flat-square)](MODIFICATIONS.md)
[![Based on MuMuAINovel](https://img.shields.io/badge/Upstream-MuMuAINovel%20(GPL%20v3)-475569?style=flat-square)](#与上游项目关系与二开差异)

[核心流程](#从选题到连载) · [功能与入口](#功能与入口) · [二开差异](#与上游项目关系与二开差异) · [Windows 本地启动](#windows-本地启动) · [使用指南](FANQIE_WORKBENCH.md) · [常见问题](#使用前常见问题) · [开发验证](#数据安全版权与开发验证)

</div>

> [!IMPORTANT]
> 本项目基于 [MuMuAINovel](https://github.com/xiamuceer-j/MuMuAINovel)（基线 [`749186d`](https://github.com/xiamuceer-j/MuMuAINovel/commit/749186d40894b40b9fd0589791fec243d42e60c9)）二次开发并遵循 [GPL v3](LICENSE) 开源；番茄发布浏览器适配器来自 [fanqie-publisher](https://github.com/rockbenben/fanqie-publisher)（MIT）。**本项目由社区独立维护，非番茄小说官方产品。**

---

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>全流程本地工作台</strong><br />
      接入自己的模型 API（兼容 OpenAI / Anthropic 等上游提供商），在同一界面完成选题、素材检索、分批大纲与长篇逐章创作。
    </td>
    <td width="50%" valign="top">
      <strong>提交意图持久化与回读核验</strong><br />
      写入前先落盘提交意图、正文快照与章节 ID，提交后回读核对平台状态；结果未知时先停止写入，避免重复创建章节。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>精修稿替换与原生定时改期</strong><br />
      支持替换已有章节、复用草稿 ID、原生分卷，以及按平台实际字数调整原生定时排期（每日最多三章，超一万字自动缩减）。
    </td>
    <td width="50%" valign="top">
      <strong>清晰二开边界与本地隐私隔离</strong><br />
      默认仅监听 <code>127.0.0.1</code>、单进程 SQLite、番茄会话本地加密；完整保留上游 <code>README_UPSTREAM.md</code>、GPL v3 与 MIT 归属说明。
    </td>
  </tr>
</table>

---

## 从选题到连载

推荐采用 **「连续创作 → 保存本地章节管理 → 作者审稿精修 → 授权提交与原生定时」** 闭环；也支持确认大纲与整批授权后由后台队列连续生成并提交（建议先在测试作品上验证模型输出与提交流程）：

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="images/workflow-zh-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="images/workflow-zh-light.svg" />
    <img src="images/workflow-zh-light.svg" alt="青墨写作工作台：从选题到番茄连载闭环" width="100%" />
  </picture>
</p>

<sub>自动适配 GitHub 深色 / 浅色模式。</sub>

- **从选题写新书**：收集带来源与抓取时间的资料，讨论人物与结局，分批形成可确认的连续章节大纲。
- **持续创作长篇**：自动注入选定资料、人物设定、前章摘要与连续性备忘录，支持随时暂停与调整。
- **已有稿件排期连载**：整理本地精修章节，核对线上已有内容，替换精修稿、留存提交回执并配置原生定时（编辑本地正文不会自动覆盖线上章节）。

<details>
<summary><strong>为什么保留提交意图与四阶段状态核对？</strong></summary>

作者平台可能出现登录失效、网络中断或修改审核延迟。青墨在确认提交前先落盘提交意图，保存章节 ID、正文快照与平台返回结果，再回读核对线上状态；遇到不明确结果时先停止写入等待核对，降低同一章被重复创建或盲目重发的风险。

界面区分 **「已接收」「待完整核对」「正文已核对」「已公开」** 四个阶段——程序核对成功仅代表平台接收并可回读，不等于平台审核通过，也不保证作品签约或流量表现。

</details>

---

## 功能与入口

| 环节 | 当前能力 | 使用入口 |
| :--- | :--- | :--- |
| **模型连接** | 自定义 API 地址、Key、模型 ID；沿用 MuMu 的提供商配置 | 模型设置 |
| **选题研究** | 检索书籍简介、题材与背景摘要，记录来源、抓取时间及采用理由，支持手动资料 | 素材库 |
| **大纲讨论** | 讨论故事方向、分批规划章节（每批最多 20 章）、编辑总纲与结局并确认连续大纲 | 大纲与讨论 |
| **持续创作** | 按章串行生成，使用前章摘要与连续性备忘录，可保存本地或整批授权后连续提交 | 自动创作 |
| **精修稿提交** | 按现有章节关系准备替换，复用符合条件的草稿，保留快照与原章节 ID | 精修稿与定时发布 |
| **原生定时与核对** | 准备排期，回读章节身份、标题、时间及可读取的完整正文，未知结果先核对 | 精修稿与定时发布 |
| **分卷与灵活改期** | 配置原生分卷；按平台字数安排每天最多三章，支持调整已有原生定时 | 工作台 API · 网页展示排期 |
| **读者反馈** | 读取最近一批公开书评（最多 50 条）生成建议，作者采纳后影响后续创作 | 读者反馈 |

> 自定义模型需兼容所选提供商协议；素材与书评检索依赖可配置的第三方阅读服务，服务不可用时支持降级为手动资料。

---

## 与上游项目关系与二开差异

青墨由 [YOIMIYA66](https://github.com/YOIMIYA66) 基于上游仓库二次开发维护，**不是从零开发**，仓库完整保留 GitHub Fork 关系与上游 Git 提交历史：

| 来源项目 | 本项目承接 / 新增范围 | 许可证与归属 |
| :--- | :--- | :--- |
| [xiamuceer-j/MuMuAINovel](https://github.com/xiamuceer-j/MuMuAINovel) | 小说项目、模型配置、编辑器、角色与大纲管理、账号体系、FastAPI / React 基础框架（基线 [`749186d`](https://github.com/xiamuceer-j/MuMuAINovel/commit/749186d40894b40b9fd0589791fec243d42e60c9)） | **GPL v3** · 版权归原作者及贡献者 |
| [rockbenben/fanqie-publisher](https://github.com/rockbenben/fanqie-publisher) | 固定版本的浏览器发布适配器，原文件未修改保留于 `backend/app/vendor/fanqie_publisher/` | **MIT** · 保留原版权声明与完整许可 |
| **青墨新增扩展** | 6 标签页番茄工作台（`FanqieWorkbench`）、素材与反馈流程、持久化任务队列、提交意图与未知结果恢复、精修稿替换、分卷、原生定时与改期回读、Windows 启动脚本及 214 项专项测试 | 随衍生项目以 **GPL v3** 发布 |

原上游说明完整保存在 [`README_UPSTREAM.md`](README_UPSTREAM.md)（其中赞助、社群、发行版与演示站均属于上游，不代表青墨维护者）；全部二开改动范围见 [`MODIFICATIONS.md`](MODIFICATIONS.md)，第三方许可清单见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。本仓库问题请提交至 [青墨 Issues](https://github.com/YOIMIYA66/qingmo-fanqie-workbench/issues)。

---

## Windows 本地启动

### 一键复制给 AI 自动部署

直接复制以下提示词发给 **Claude Code / Codex CLI / Antigravity / Cursor / Qoder CLI**，即可自动检查环境、部署本地工作台并启动校验：

```text
请帮我在 Windows 本机部署并启动 YOIMIYA66/qingmo-fanqie-workbench：

1. 检查前置环境：PowerShell 7（`pwsh --version`）、`git --version`、`uv --version`、`node -v`（要求 20.19+ 或 22.12+）；如有缺失请先告诉我安装方式。
2. 将 `https://github.com/YOIMIYA66/qingmo-fanqie-workbench.git` 克隆到合适本地目录（如目录不明确请先向我确认）。
3. 说明首次安装会下载依赖、Playwright Chromium 与约 480 MB 上游 ONNX 记忆模型（不入库），确认后执行 `./scripts/setup-fanqie.ps1`。
4. 启动本地服务 `./scripts/start-fanqie.ps1`（如 8000 端口冲突则改用 `-Port 8001`），验证 `http://127.0.0.1:8000`（或对应端口）可访问。
5. 安全边界：不要使用未验证的上游 Docker 配置执行番茄浏览器发布；绝不要索取、打印或提交我的番茄账号密码、Cookie、模型 API Key 或 `backend/.env` / `backend/data/`；启动完成后提醒我自行在浏览器设置本地工作台登录、配置模型 API，并先在番茄作者平台创建测试作品绑定验证。
```

### 手动安装与启动

准备 **PowerShell 7**、**Git**、**uv**、**Node.js 20.19+ 或 22.12+**。脚本使用 Python 3.12，首次安装会下载依赖、Playwright Chromium 与上游所需的 ONNX 记忆模型（约 480 MB，不入库）：

```powershell
git clone https://github.com/YOIMIYA66/qingmo-fanqie-workbench.git
cd qingmo-fanqie-workbench
./scripts/setup-fanqie.ps1
./scripts/start-fanqie.ps1
```

启动后访问 <http://127.0.0.1:8000>（后续可直接双击 `启动番茄工作台.cmd`；端口冲突可运行 `./scripts/start-fanqie.ps1 -Port 8001`）：

1. 首次启动需自行设置工作台本地用户名与密码（与番茄账号密码无关）。
2. 先在番茄作者平台创建作品，再于工作台内配置模型 API 并打开独立登录窗口绑定目标作品。
3. 上传期间需保持本机后端运行；全部原生定时提交并核验完成后，发布由番茄平台执行，无需电脑持续开机。

> [!NOTE]
> 完整操作与边界说明见 [青墨写作工作台使用指南](FANQIE_WORKBENCH.md)。仓库中继承自上游的 Docker 配置尚未验证青墨的容器登录与浏览器发布流程，请优先使用上述 Windows 本地启动方式；上游 Docker 自动推送工作流不会在本仓库发布镜像。

---

## 使用前常见问题

<details>
<summary><strong>展开查看 5 个常见使用问题（在线演示 / 发布方式 / 每日三章 / 抓书边界 / 后台运行）</strong></summary>

- **有在线演示或免安装版吗？**
  目前仅提供源码与 Windows 本地安装脚本，无公开演示站或预装账号；上游的演示站、镜像与发行包不等于青墨版本。
- **是调用番茄官方 API 发布吗？**
  否。通过独立 Chromium 会话操作作者网页，首次登录及验证码由作者手动完成；平台网页改版时仍可能需要同步更新适配器。
- **可以每天自动发三章吗？**
  首次精修稿排期默认每天北京时间 08:00 两章；已有原生定时可通过 [改期 API](FANQIE_WORKBENCH.md#已提交章节改期) 按顺序调整为每天最多三章（按平台实际字数计算，合计超一万字自动减少，尾章按剩余安排；当前支持提前或保持原时间）。
- **会抓取整本他人小说，或据评论自动重写已发章节吗？**
  不会。检索仅限书籍简介、题材、背景摘要与近期公开书评（最多 50 条），不下载整本他人小说；反馈建议须作者人工采纳，且仅影响后续创作，不会覆盖已发布章节。
- **写作时需要一直开着浏览器页面吗？**
  可关闭网页标签，但后台队列运行期间需保持电脑与后端进程在线；所有原生定时由番茄接收并核验后即由平台按时发布。

</details>

---

## 数据安全、版权与开发验证

<details>
<summary><strong>展开查看本地数据路径、版权边界与开发回归测试命令</strong></summary>

### 数据与版权
- 仓库仅含源码、测试与文档，不含维护者的小说、模型 Key、作者 Cookie、数据库或会话密钥。
- 本地敏感数据位于 `backend/.env`、`backend/data/`（含 SQLite 库与加密会话密钥 `fanqie-session.key`）、`data/` 与 `backend/storage/`，均已通过 `.gitignore` 忽略，请勿提交到公开仓库。
- 分发衍生版本须遵守 [GPL v3](LICENSE)，并保留 MIT 适配器及全部版权/许可声明（详见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)）。

### 开发与回归验证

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

自动化测试使用隔离数据库与模拟平台，浏览器回归仅操作本地 HTML，不登录或提交真实作品；完整验证范围与已知限制见 [`MODIFICATIONS.md`](MODIFICATIONS.md)。

</details>

---

<sub>修改说明：2026-10-09，YOIMIYA66 将本首页改为青墨介绍，原上游 README 原样保存为 [README_UPSTREAM.md](README_UPSTREAM.md)，保留原作者与第三方全部版权及无担保条款。</sub>
