# Ecom-AI-Flow

基于 **Langflow** 与 **FastAPI** 构建的跨境电商 AI 全链路工作台与自研独立站系统，打通「**全网选品 → 多语 Listing 与母版套图 → 首帧锚定商品视频 → 人工审核与打回返工 → 自研独立站 / Shopify 上架 → 轻 ERP 业财闭环**」。

## 核心能力

- **5 节点工作流画布驱动（Langflow DAG）**：`custom_components/ecommerce/` 提供选品、图文创意、短视频、审核返工、上架与 ERP 同步 5 个可视化节点，后台队列通过 `lfx.graph.Graph` 动态加载画布拓扑（[flows/ecom_full_pipeline.json](flows/ecom_full_pipeline.json)）执行。
- **国内商家视角双栏工作台**：采用固定视口极简布局与明暗双主题，涵盖「概览、新建商品、审核、订单、ERP、系统」6 大独立模块与全局搜索、多币种切换（人民币 ¥ / 美元 $）、非阻塞任务进度浮窗。
- **自研多语多币独立站（`/store`）**：开箱即用的 C 端独立站前台，支持英语 / 德语 / 日语自动切换、美元 / 欧元 / 日元实时折算与下单闭环，并兼容 Shopify Admin REST 幂等存草稿 / 正式上架。
- **轻 ERP 业财一体**：自动生成 SKU 库存台账，下单自动扣减库存、跌破安全库存自动触发采购补货单、订单自动拆账核算净利与团队绩效提成，支持导出对账单 CSV。
- **一致性视觉生成与异步容错**：
  - 图 #1 定母版造型，图 #2~#N 自动参考图 #1 执行以图生图换视角（`img2img_series`）；
  - 默认锁定已采纳主图作为 `MiniMax-H3` 首帧生成商品一致视频（I2V），并由大模型结合上下文精修运镜词；
  - 视频网关支持提交即落盘任务凭证、云端 `transferring` 转存自适应宽限（`VIDEO_POLL_TIMEOUT_SEC` + `VIDEO_TRANSFER_GRACE_SEC`），超时未回传可通过前端「同步云端视频」按钮零费用取回成品；
  - 支持审核打回后上传/粘贴参考图定向重跑对应环节，保留旧版已采纳资产直至新版本生成完毕。
- **双层轻量记忆**：单品内通过 `WorkflowMemory` 在节点间传递视觉身份证、审稿约束与交接轨迹；跨商品通过 SQLite `store_memories` 实现零费用选品去重防撞款与置顶规则约束。
- **按模块热感知配置（`MOCK_MODE=auto`）**：`.env` 实时热加载，已填密钥的模块自动启用真实接口，未配置模块自动降级本地模拟，测试环境通过 `ECOM_FORCE_MOCK=true` 与独立临时路径完全隔离。

## 默认模型与网关配置

- **大模型大脑**：`deepseek-chat`（兼容 OpenAI 接口）
- **生图模型**：`gpt-image-2.6-sunburst`（兼容 `/images/generations` 与 `/responses` 及图生图参考图传入）
- **视频模型**：`MiniMax-H3`（默认支持 `768P` 标清 / `2K` 超清及首帧图生视频）

## 快速开始

### 1. 环境准备

```bash
conda create -n ecom-flow python=3.12 -y
conda activate ecom-flow
pip install -r requirements.txt

# Linux / macOS
cp .env.example .env
# Windows PowerShell
copy .env.example .env
```

按需在 `.env` 中填入对应模块的 API Key；未配置的模块保持 `MOCK_MODE=auto` 即可使用内置模拟数据完整体验全链路。

### 2. 启动服务

**Windows 一键管理脚本（推荐）：**

```powershell
# 启动运营工作台（8501）与 Langflow 画布（7860）
.\scripts\start_all.ps1 start

# 仅重启运营工作台
.\scripts\start_all.ps1 restart -OnlyDashboard

# 查看状态 / 停止
.\scripts\start_all.ps1 status
.\scripts\start_all.ps1 stop
```

**macOS / Linux（或手动启动）：**

```bash
# 终端 1：运营工作台与自研独立站（默认 http://127.0.0.1:8501）
uvicorn ops_dashboard.app:app --host 127.0.0.1 --port 8501

# 终端 2（可选）：Langflow 工作流画布（默认 http://127.0.0.1:7860）
LANGFLOW_COMPONENTS_PATH=./custom_components LANGFLOW_LOAD_FLOWS_PATH=./flows python scripts/run_langflow.py run --host 127.0.0.1 --port 7860
```

## 自动化测试

全仓测试均采用模拟隔离机制（`ECOM_FORCE_MOCK=true` + 临时目录），不触发外部付费 API、不污染本地运行库，请在项目根目录运行：

```bash
python -W error::SyntaxWarning -m tests.test_e2e_mock
python -W error::SyntaxWarning -m tests.test_async_jobs_and_video
python -W error::SyntaxWarning -m tests.test_langflow_sync
python -W error::SyntaxWarning -m tests.test_self_hosted_commerce
python -W error::SyntaxWarning -m tests.test_erp_closed_loop
python -W error::SyntaxWarning -m tests.test_autopilot_and_rework
python -W error::SyntaxWarning -m tests.test_workflow_driven_engine
python -W error::SyntaxWarning -m tests.test_video_i2v_consistency
python -W error::SyntaxWarning -m tests.test_workflow_memory_context
python -W error::SyntaxWarning -m tests.test_video_async_resilience
```

## 目录结构

```text
ecom-ai-flow/
├── custom_components/ecommerce/  # Langflow 5 个电商业务自定义组件
├── ecom_core/                    # 配置热读、数据契约、网关、业务流水线、队列、记忆与轻 ERP
├── flows/                        # 预置 5 节点全链路工作流 JSON
├── ops_dashboard/                # FastAPI 后端与原生静态工作台及独立站前台（static/*）
├── scripts/                      # 工作流构建、Windows 启停与跨平台启动脚本
├── tests/                        # 10 套全链路与契约回归测试
├── .env.example                  # 环境变量配置模板
├── CHANGELOG.md                  # 版本更新日志
└── LICENSE                       # MIT 开源许可证
```

## 开源协议

基于 [MIT License](LICENSE) 开源。
