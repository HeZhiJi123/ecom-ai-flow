# Ecom-AI-Flow

基于 **Langflow** 与 **FastAPI** 构建的跨境电商 AI 全链路工作流与运营审核工作台，覆盖「**选品评估 → 英文 Listing 文案 & 并发场景主图 → 商品短视频 → 人工对比审核 → Shopify 幂等草稿/上架**」完整闭环。

## 核心特性

- **按模块自动感知配置（`MOCK_MODE=auto`）**：`.env` 实时热加载，已填写有效密钥的模块自动调用真实接口，未配置模块自动降级为模拟模式（Mock），零成本即可完整体验工作台闭环。
- **解耦模型网关（`ecom_core/model_gateway.py`）**：
  - **大模型大脑**：默认 `deepseek-chat`（兼容 OpenAI 接口），负责选品评分、毛利测算、合规初筛、中英文卖点与生图导演词。
  - **AI 生图**：默认 `Doubao-Seedream-5.0-flash` 并发生成多张主图，支持「按词直出 / 原图微调」与单素材 Prompt 复用。
  - **AI 视频**：默认 `MiniMax-H3`（`768P` / `16:9`），支持单次自定义运镜提示词、画幅比例与清晰度覆盖，以及双端点轮询与实时进度追踪。
- **非阻塞异步队列与精细可观测**：全链路建品、生图重绘与视频渲染均在后台线程池执行；工作台提供全局任务进度胶囊、素材骨架占位、按环节聚合的耗时/费用观测表及逐次调用下钻弹窗。
- **固定视口双栏运营审核台**：支持浅色高定（Editorial Light）与暗夜工作室（Obsidian Dark）双主题一键切换、CNY / USD 双币换算、原图 vs 生成素材对比、标题行内保存、以及 Shopify Admin REST 幂等存草稿 / 正式上架。
- **Langflow 4 节点可视化编排**：`custom_components/ecommerce/` 提供选品、创意、视频、上架 4 个自定义节点，启动时自动加载预置流程 `flows/ecom_full_pipeline.json`。

## 快速开始

### 1. 准备 Python 3.12 环境与配置

```bash
conda create -n ecom-flow python=3.12 -y
conda activate ecom-flow
pip install -r requirements.txt

# Linux / macOS
cp .env.example .env
# Windows PowerShell
copy .env.example .env
```

按需编辑 `.env` 中的 `LLM_API_KEY`、`IMAGE_API_KEY`、`VIDEO_API_KEY`、`SHOPIFY_SHOP_DOMAIN`、`SHOPIFY_ACCESS_TOKEN`；未填写的模块保持 `MOCK_MODE=auto` 即可自动走本地模拟。

### 2. 启动服务

**Windows 一键管理脚本（推荐）：**

```powershell
# 启动运营工作台（8501）+ Langflow 画布（7860）
.\scripts\start_all.ps1 start

# 仅重启轻量运营工作台
.\scripts\start_all.ps1 restart -OnlyDashboard

# 查看状态 / 停止 / 如需国内 PyPI 镜像可传 -PipIndexUrl
.\scripts\start_all.ps1 status
.\scripts\start_all.ps1 stop
.\scripts\start_all.ps1 start -Auto -PipIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple
```

**macOS / Linux（或手动命令行）：**

```bash
# 终端 1：启动运营审核工作台（默认 http://127.0.0.1:8501）
uvicorn ops_dashboard.app:app --host 127.0.0.1 --port 8501

# 终端 2（可选）：启动 Langflow 画布（默认 http://127.0.0.1:7860）
LANGFLOW_COMPONENTS_PATH=./custom_components LANGFLOW_LOAD_FLOWS_PATH=./flows python scripts/run_langflow.py run --host 127.0.0.1 --port 7860
```

## 自动化测试

```bash
# 在项目根目录运行（使用 ECOM_FORCE_MOCK 隔离环境，不消耗真实额度）
python -W error::SyntaxWarning -m tests.test_e2e_mock

# 异步队列、MiniMax-H3 解析、自定义提示词与前端静态校验
python -W error::SyntaxWarning -m tests.test_async_jobs_and_video
```

## 目录结构

```text
ecom-ai-flow/
├── custom_components/ecommerce/  # Langflow 4 个电商自定义组件
├── ecom_core/                    # 配置热加载、数据契约、网关、流水线、异步队列、SQLite 账本与 Shopify 适配器
├── flows/                        # 预置 4 节点全链路工作流 JSON
├── ops_dashboard/                # FastAPI 服务与原生静态双栏工作台（static/index.html, style.css, app.js）
├── scripts/                      # 工作流构建、Windows 一键启停与兼容性启动封装
├── tests/                        # Mock 端到端与异步/UI 回归测试
├── .env.example                  # 环境变量配置模板
├── LICENSE                       # MIT 开源许可证
└── requirements.txt              # Python 依赖清单
```

## 开源协议

基于 [MIT License](LICENSE) 开源。
