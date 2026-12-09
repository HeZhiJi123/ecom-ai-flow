# Ecom-AI-Flow 2.0

基于 **FastAPI**、**原生异步 DAG 引擎** 与 **SQLite 冷热分离持久化架构** 构建的跨境电商 AI 全链路工作台与自研独立站系统，打通「**① 全网选品与公开数据集接入 → ② 供应链找厂比价与样品门禁 → ③ 纯净中文提示词生图与首帧一致短视频 → ④ 双栏审核、打回返工与合规上架 → ⑤ 5 渠道引流与创意赛马 → ⑥ 获客漏斗、优惠券与 CRM 召回 → ⑦ 6 段跨境物流与 RMA 冲账 → ⑧ 轻 ERP 业财一体与 AI 店群记忆反哺**」全闭环。

## 核心能力

- **8 段全链路实时经营沙盘与百倍引擎**：
  - 采用进程内原生异步 DAG 引擎（`ecom_core/dag_engine.py`，零 `lfx` 运行时反射开销），保留标准 `flows/ecom_full_pipeline.json` 工作流拓扑兼容；
  - 结合 SQLite WAL 持久连接池、20+ 复合索引、`product_blobs` 冷热分离与列表分页稀疏投影（500 / 2000 SKU 全页刷新 `< 30 KB`、`<= 50 ms`）；
  - 配备事件驱动经营时钟（小时/天/30 天一键推演）、L2 盈利/退货反哺选品记忆飞轮与 SSE 实时增量推送。
- **供应链选厂闭环与上架硬门禁**：
  - 新品自动匹配国内产业带认证工厂，提供阶梯价、MOQ、交期与 `1688 比价 ↗` 直达检索，支持寄样/质检状态流转、人工录入新工厂与主/备供应商锁定；
  - 正式上架强制执行「合规通过 + 已确认主供应商」双门禁（支持存草稿）；锁厂后原子反写商品采购成本与 ERP 库存单价，并联动手动及低库存自动采购单。
- **商业级灰阶工作台（7 模块原生前端）**：
  - 严格遵循 `4/8/12/16/24/32px` 间距、光学同心圆角、等宽数字 `tabular-nums`、纯灰阶 + 单强调蓝（涨幅专属绿）与原生 SVG 图表（零外链 CDN、明暗双主题）；
  - **严格语种双轨隔离**：国内运营工作台全面纯中文展示，海外 C 端独立站（`/store`）全英文及多语种（英语 / 德语 / 日语）零中文泄漏，支持真实公开跨境商品数据导入（UCI / Kaggle、DummyJSON 等实拍图库）。
- **本机双浏览器自动化验收与防强缓存**：
  - 服务端下发 `no-store` 策略与静态资源指纹 `?v=<hash>`；
  - 提供 [verify_live_browsers.py](scripts/verify_live_browsers.py)，直接驱动本机桌面版 Google Chrome 与 Microsoft Edge 在 `1440×900` 与 `1280×720` 双视口执行真实点击交互、零溢卡布局审计、暗夜主题与 `/store` 纯英文验收（支持 `--show` 弹出桌面窗口观摩）。

## 默认模型与网关配置

- **大模型大脑**：`deepseek-chat`（兼容 OpenAI 接口）
- **生图模型**：`gpt-image-2.6-sunburst`（兼容 `/images/generations` 与 `/responses` 及图生图参考图传入）
- **视频模型**：`MiniMax-H3`（默认支持 `768P` 标清 / `2K` 超清及首帧图生视频 I2V）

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

按需在 `.env` 中填入对应模块的 API Key；未配置的模块保持 `MOCK_MODE=auto` 即可使用内置本地模拟与公开数据集完整体验全链路。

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
# 运营工作台与自研独立站（默认 http://127.0.0.1:8501）
uvicorn ops_dashboard.app:app --host 127.0.0.1 --port 8501
```

## 自动化测试与百倍压测

全仓测试均采用模拟隔离机制（`ECOM_FORCE_MOCK=true` + 临时目录），不触发外部付费 API、不污染本地运行库，请在项目根目录运行：

```bash
# 全量运行 16 套自动化回归与 Chrome/Edge 双浏览器 TDD（45 项用例）
ECOM_FORCE_MOCK=true python -W error::SyntaxWarning -m pytest tests -v

# 运行百倍性能与 30 KB 载荷硬门禁基准
ECOM_FORCE_MOCK=true python -W error::SyntaxWarning scripts/bench_100x.py

# 启动真实端口（如 8501）后，运行本机 Chrome + Edge 独立桌面窗口验收（可加 --show 弹窗观摩）
python -W error::SyntaxWarning scripts/verify_live_browsers.py --url http://127.0.0.1:8501 --show
```

## 目录结构

```text
ecom-ai-flow/
├── custom_components/ecommerce/  # 5 个可视化编排节点组件（兼容 Langflow 画布导出）
├── ecom_core/                    # 原生异步 DAG、SQLite 持久池、供应链选厂、引流/CRM/履约/ERP 与沙盘引擎
├── flows/                        # 预置 5 节点标准工作流拓扑 JSON
├── ops_dashboard/                # FastAPI 后端与 7 模块原生前端工作台 + /store 2.0 独立站（static/*）
├── scripts/                      # Windows 运维脚本、百倍压测与桌面双浏览器实测验收脚本
├── tests/                        # 16 套全链路、性能门禁、供应链门禁与多浏览器同步 TDD 测试
├── .env.example                  # 环境变量配置模板
├── CHANGELOG.md                  # 语义化版本更新日志
├── requirements.txt              # 核心运行与验收依赖清单
└── LICENSE                       # MIT 开源许可证
```

## 开源协议

基于 [MIT License](LICENSE) 开源。
