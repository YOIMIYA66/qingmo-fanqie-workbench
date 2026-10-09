# 第三方来源、版权与许可

本文件记录青墨写作工作台公开源码的来源。核对日期：2026-10-09。它不替代各许可证原文，也不表示取得了任何平台官方合作、商标或内容使用授权。

## MuMuAINovel：主要上游

- 项目：<https://github.com/xiamuceer-j/MuMuAINovel>
- 本衍生版本基线：`749186d40894b40b9fd0589791fec243d42e60c9`。
- 许可：[GNU General Public License v3.0](LICENSE)，根目录许可证原文保持不变。
- 原作者及贡献者保留其原有版权；Git 历史保留贡献者署名。[原版 README](README_UPSTREAM.md) 原样保存，含原版致谢和说明。
- YOIMIYA66 在 2026-10-06 至 2026-10-09 添加的工作台及修改随本衍生项目按 GPL v3 分发。文件范围见 [MODIFICATIONS.md](MODIFICATIONS.md)；被改动的上游程序文件带有修改日期说明。

分发修改版本时应遵守 GPL v3，包括保留相关声明、注明修改及日期，并按其要求向接收者提供对应源码及必要构建/安装材料。向外提供二进制、容器或安装包时，还须处理对应源码等分发义务；本次发布的是源码仓库，没有发布预装账号或二进制包。

## fanqie-publisher：直接包含的 MIT 代码

- 作者与项目：[rockbenben/fanqie-publisher](https://github.com/rockbenben/fanqie-publisher)。
- 固定提交：`56b80498d916e910dee11017ef9559ce66c10fce`。
- 上游文件：[`fanqie_upload.py`](https://github.com/rockbenben/fanqie-publisher/blob/56b80498d916e910dee11017ef9559ce66c10fce/fanqie_upload.py)。
- 本地副本：[backend/app/vendor/fanqie_publisher/upstream.py](backend/app/vendor/fanqie_publisher/upstream.py)。该文件未经修改；Git blob SHA 为 `dacfd06ade026394b421214e22a553ce8fbb0ff0`，与固定上游版本一致。
- [MIT 许可证及 rockbenben 版权声明](backend/app/vendor/fanqie_publisher/LICENSE) 原样保留；许可证 blob SHA 为 `1c5d0fa95d25544789edc583b7efef0cf6547f1d`。另见[适配器来源说明](backend/app/vendor/fanqie_publisher/NOTICE.md)。

该组件自身仍保留 MIT 许可。它与 GPL v3 主体组合发布，不把主项目整体改为 MIT，也不把第三方代码宣称为青墨原创。

## 外部接口参考与运行时依赖

- 阅读接口约定参考 [fysh1010/mcp-server-fanqie](https://github.com/fysh1010/mcp-server-fanqie)（该项目标示 MIT）。青墨独立实现 HTTP 客户端，本仓库未包含该 MCP 服务的实现。默认服务地址及可配置项见使用指南。外部服务可用性、运营者和内容权利不由其代码许可证保证。
- Python 依赖见 [backend/requirements.txt](backend/requirements.txt) 与 [backend/requirements-fanqie.txt](backend/requirements-fanqie.txt)；前端依赖及锁文件见 [frontend/package.json](frontend/package.json) 与 [frontend/package-lock.json](frontend/package-lock.json)。依赖继续适用各自许可证。仓库未提交 `.venv`、`node_modules`、Chromium、ONNX 权重或构建产物；下载安装、再分发这些组件时应另行遵守其许可。
- 维基百科、搜索摘要、书籍简介和读者评论属于外部内容，不适用本仓库 GPL 许可。保留来源并根据具体权利和使用方式判断是否可引用、改编或发布。

## 名称与内容边界

“番茄小说”等名称仅用于说明兼容的目标平台；相关名称、标识和作品权利归各自权利人。青墨与番茄平台没有在此声明任何官方隶属、合作或背书关系。

原版 UI、图片、赞助链接及社群信息继承自 MuMuAINovel。它们不是青墨新增的合作或服务承诺，也不表示商标被重新许可。GPL/MIT 对程序代码的授权不自动覆盖用户输入、小说内容、模型输出中的第三方表达或平台的使用条款。
