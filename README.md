# AI 自动化测试平台

个人本地运行的 AI 测试工作台：把 PRD / OpenAPI / DDL 文档导入，AI 帮你拆需求、生成测试点与用例，人工审核后导出 Excel 或 pytest 脚本。

## 双击启动（推荐）

在 Finder 中双击即可，无需输入命令：

- 桌面「启动 AI 测试平台.command」
- 或项目根目录「启动平台.command」

脚本会自动定位后端/前端目录、缺失时构建前端、升级数据库、启动服务并打开浏览器。
停止：双击桌面「停止 AI 测试平台.command」。

> 首次若 macOS 提示无法打开：右键 → 打开；或终端执行一次 `chmod +x 启动平台.command`。
> 也可把桌面 .command 拖到 Dock 长期使用。
> Windows 不支持 .command：请按 `docs/05-平台使用说明.md` 的「方式三：Windows」手动启动。

## 命令行启动

```bash
# 1. 前端构建
cd frontend && npm install && npm run build

# 2. 后端（配置 backend/.env：ATP_LLM_API_KEY、ATP_SECRET_KEY）
cd ../backend && source .venv/bin/activate
python -m app.cli initdb
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

> 必须绑定 `127.0.0.1`：平台无鉴权，绑定到 `0.0.0.0` 会让同网段设备直接访问并改写你的测试资产。

打开 http://127.0.0.1:8000

## 验证

```bash
cd backend && ./.venv/bin/python -m pytest tests -q   # 基线 472 passed
cd ../frontend && npm run build
```

## 文档索引

| 文档 | 内容 |
|---|---|
| `AGENTS.md` | AI 协作硬约束与代码地图（改代码前必读） |
| `docs/00-AI开发工程规范.md` | 最高行为规范（用户指定，冲突时优先） |
| `docs/10-产品需求全景-现状版.md` | **现状全景（推荐评审入口）**：功能矩阵/主链路/安全基线/结构健康度/路线图/文档导航（数据模型/API/不变量等权威内容见 04/05/08） |
| `docs/11-核心处理链路架构审计与可信度优化方案.md` | 核心链路可信度升级方案（A1/A2/A3/B2/C1/C2 已实施，含实施进展） |
| `docs/12-核心处理链路可信度升级-人工验证手册.md` | **人工验证与边验证边修复手册**（明天验证直接读它） |
| `docs/13-文档目录与维护指南.md` | **文档目录架构**：每份文档定位/单一事实来源/防漂移口径/维护规则 |
| `docs/14-Chrome端E2E自测Agent提示词.md` | **Chrome 端 E2E 自测 Agent**：隔离环境/三页场景矩阵/证据与报告模板（新对话开测直接读它） |
| `docs/01-产品需求总框架.md` | 产品愿景与路线 |
| `docs/02-V1.0产品需求与范围说明书.md` | V1.0 需求与验收标准 |
| `docs/04-程序员交接文档.md` | 架构/文件索引/不变量/开发任务导航 |
| `docs/05-平台使用说明.md` | 使用手册（业务+运维） |
| `docs/06-迭代记录.md` | 迭代历史（每次迭代必须追加） |
| `docs/08-新对话启动上下文.md` | 压缩快照：新对话窗口直接复制/让 AI 读它 |
| `docs/archive/` | 历史文档：已实施的阶段计划（03/07/09）、审计快照与补丁 |
