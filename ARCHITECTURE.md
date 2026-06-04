# AI 量化交易系统架构设计

> 数据源：AKShare / TuShare（过渡到同花顺 iFinD）  
> 标的：A股（日频）、期货、期权、多资产组合  
> 技术栈：Python（业务层）+ Rust（高性能核心）

---

## 一、系统总览

```
┌──────────────────────────────────────────────────────────────┐
│                        Monitoring（监控报警）                  │
└───────────────────────────┬──────────────────────────────────┘
                            │ 全层观测
┌───────────┐  ┌──────────┐ │ ┌──────────┐  ┌───────────────┐
│Data Layer │→ │Research  │ │ │Backtest  │  │Portfolio/Acct │
│  数据层   │  │  研究层  │ │ │  回测层  │  │  组合/记账层  │
└───────────┘  └──────────┘ │ └──────────┘  └───────────────┘
      │               │     │       │               ↑
      ▼               ▼     │       ▼               │
┌──────────────────────┐    │ ┌──────────┐  ┌──────────────┐
│   Strategy Engine    │←───┘ │   Risk   │  │  Execution   │
│     策略引擎          │      │  Manager │→ │   执行层     │
└──────────────────────┘      └──────────┘  └──────────────┘
```

---

## 二、各层详细设计

### 1. Data Layer（数据层）

**职责**：提供干净、可靠、版本化的市场数据

**组件**：
- `DataFetcher`：统一接口封装（akshare / tushare / 同花顺 iFinD）
- `DataCleaner`（Rust）：高性能数据清洗，异常值检测，复权计算
- `DataStore`：本地数据库（DuckDB 列存储，适合时序分析）
- `DataScheduler`：定时拉取，增量更新

**数据类型**：
| 类型 | 频率 | 来源 |
|------|------|------|
| A股日K | 日频 | AKShare |
| 期货主连 | 日/分钟 | AKShare |
| 期权链 | 日频 | AKShare |
| 财务数据 | 季频 | TuShare |
| 宏观数据 | 月频 | AKShare |
| 资金流向 | 日频 | AKShare |

**目录结构**：
```
data_layer/
├── fetchers/
│   ├── akshare_fetcher.py
│   ├── tushare_fetcher.py
│   └── ths_fetcher.py          # 同花顺（后期接入）
├── cleaner/                     # Rust 实现
│   ├── src/lib.rs
│   └── Cargo.toml
├── store/
│   ├── duckdb_store.py
│   └── schema.sql
└── scheduler.py
```

**关键接口**：
```python
class DataProvider:
    def get_ohlcv(self, symbol: str, start: date, end: date, freq: str) -> pd.DataFrame
    def get_financials(self, symbol: str, report_type: str) -> pd.DataFrame
    def get_options_chain(self, underlying: str, date: date) -> pd.DataFrame
    def get_futures_chain(self, variety: str) -> pd.DataFrame
```

---

### 2. Research（研究层）

**职责**：因子挖掘、策略假设验证、AI模型训练

**组件**：
- `FactorEngine`：多因子计算（动量、价值、质量、情绪）
- `AlphaLab`：Jupyter notebook 环境 + 因子分析工具
- `MLTrainer`：训练预测模型（LightGBM、时序模型）
- `FeatureStore`：因子特征缓存

**支持的 AI 模型类型**：
- 截面选股：LightGBM / XGBoost 排序模型
- 时序预测：LSTM / Transformer 价格/波动率预测
- 强化学习：PPO / SAC 用于多资产组合分配
- NLP：财报/公告情绪分析

**目录结构**：
```
research/
├── factors/
│   ├── technical.py         # 技术面因子
│   ├── fundamental.py       # 基本面因子
│   ├── sentiment.py         # 情绪因子
│   └── alternative.py       # 另类因子
├── models/
│   ├── lgbm_ranker.py
│   ├── lstm_predictor.py
│   └── rl_allocator.py
├── notebooks/               # 研究 notebook
└── feature_store.py
```

---

### 3. Backtest（回测层）

**职责**：按时间顺序严格模拟真实交易，防止未来数据泄露

**核心原则**：
- 严格时间顺序（point-in-time），使用财务数据的发布日而非报告日
- 真实成本模型（佣金、滑点、冲击成本）
- 支持多资产、多策略并行回测

**组件**（核心用 Rust 实现，速度提升 10-50x）：
- `EventEngine`（Rust）：事件驱动引擎，处理 Bar/Tick/Order/Fill 事件
- `SimBroker`（Rust）：模拟券商，撮合引擎
- `BacktestRunner`（Python）：回测编排，参数扫描
- `PerformanceAnalyzer`（Python）：夏普、最大回撤、IC 等指标

**回测结果输出**：
```python
BacktestResult:
  - equity_curve: pd.Series
  - trades: pd.DataFrame
  - metrics: {sharpe, max_dd, calmar, win_rate, ...}
  - factor_attribution: pd.DataFrame
```

**目录结构**：
```
backtest/
├── engine/                  # Rust 核心
│   ├── src/
│   │   ├── event.rs
│   │   ├── broker.rs
│   │   └── lib.rs
│   └── Cargo.toml
├── runner.py
├── cost_model.py
└── performance.py
```

---

### 4. Strategy Engine（策略引擎）

**职责**：消费市场数据和研究信号，输出目标仓位

**策略类型**：
| 策略 | 标的 | 模型 |
|------|------|------|
| 多因子选股 | A股 | LightGBM 排序 |
| CTA趋势跟踪 | 期货 | 动量/均线系统 |
| 波动率套利 | 期权 | Delta 中性 |
| 宏观轮动 | 多资产 | RL / 风险平价 |

**接口规范**：
```python
class BaseStrategy:
    def on_bar(self, bar: Bar) -> dict[str, float]  # symbol -> 目标权重
    def on_factor(self, factors: pd.DataFrame) -> dict[str, float]
    def get_target_positions(self) -> TargetPortfolio
```

**目录结构**：
```
strategy/
├── base.py
├── alpha_stock.py           # A股多因子
├── cta_futures.py           # 期货CTA
├── options_vol.py           # 期权波动率
└── macro_rotation.py        # 宏观轮动
```

---

### 5. Risk Manager（风险管理层）

**职责**：在策略目标仓位和实际下单之间加一道防护网

**规则体系**：
```
仓位限制：
  - 单票最大仓位 ≤ 5%（股票）
  - 单品种期货 ≤ 10%
  - 行业集中度 ≤ 30%

损失限制：
  - 单日最大亏损 ≤ 2%（触发熔断，停止交易）
  - 最大回撤警戒线 ≤ 10%（降仓至50%）
  - 最大回撤止损线 ≤ 15%（全部平仓）

风险指标：
  - 组合 VaR（95%，1日）≤ 1.5%
  - 希腊值管理（期权 Delta/Gamma/Vega 限制）
```

**组件**：
- `PositionLimiter`：仓位检查
- `DrawdownGuard`：回撤保护
- `VaRCalculator`（Rust）：快速 Monte Carlo VaR
- `GreeksMonitor`：期权风险敞口

---

### 6. Execution（执行层）

**职责**：将目标仓位转化为订单，并与券商/期货公司交互

**执行流程**：
```
目标仓位 → 差量计算 → 订单拆分 → 智能路由 → 下单 → 回报处理
```

**组件**：
- `OrderManager`：订单生命周期管理（PENDING/SUBMITTED/FILLED/CANCELLED）
- `AlgoExecutor`：执行算法（TWAP / VWAP / 冰山单）
- `BrokerAdapter`：券商接口适配
  - `SimAdapter`：回测/模拟交易
  - `XTPAdapter`：中泰 XTP（实盘股票）
  - `CtpAdapter`：CTP（实盘期货）

**目录结构**：
```
execution/
├── order_manager.py
├── algo/
│   ├── twap.py
│   └── vwap.py
└── brokers/
    ├── sim_broker.py
    ├── xtp_broker.py
    └── ctp_broker.py
```

---

### 7. Portfolio / Accounting（组合记账层）

**职责**：实时维护账户状态，计算 PnL

**核心数据结构**：
```python
Portfolio:
  cash: float
  positions: dict[str, Position]      # symbol -> 持仓
  nav: float                           # 净资产值
  daily_pnl: float
  total_pnl: float

Position:
  symbol: str
  quantity: int
  avg_cost: float
  market_value: float
  unrealized_pnl: float
  realized_pnl: float
```

**功能**：
- 实时 MTM（按市价估值）
- 交易流水记录
- 日终对账（与券商账单比对）
- 归因分析（因子归因、交易归因）

---

### 8. Monitoring（监控报警层）

**职责**：全链路观测，发现异常并及时报警

**监控维度**：
| 维度 | 指标 | 报警阈值 |
|------|------|----------|
| 数据质量 | 缺失率、延迟 | >5分钟延迟 |
| 策略表现 | 当日PnL | 亏损>1% |
| 风险敞口 | VaR、回撤 | 超风控线 |
| 系统健康 | CPU/内存、错误日志 | 异常崩溃 |
| 订单执行 | 成交率、滑点 | 滑点>20bp |

**技术实现**：
- 指标采集：Prometheus + 自定义 metrics
- 可视化：Grafana dashboard
- 报警通道：企业微信 / 邮件 / 短信
- 日志：结构化 JSON 日志 → Loki

---

## 三、项目目录结构

```
quant_system/
├── data_layer/
├── research/
├── backtest/
├── strategy/
├── risk_manager/
├── execution/
├── portfolio/
├── monitoring/
├── core/                    # 共享模型、事件总线
│   ├── events.py
│   ├── models.py            # Bar, Order, Position 等数据类
│   └── config.py
├── rust_core/               # Rust 加速核心
│   ├── src/
│   └── Cargo.toml
├── tests/
├── notebooks/               # 研究用 Jupyter
├── configs/
│   ├── live.yaml
│   └── backtest.yaml
├── pyproject.toml
└── README.md
```

---

## 四、技术依赖清单

### Python
| 用途 | 库 |
|------|----|
| 数据获取 | akshare, tushare |
| 数据处理 | pandas, polars, numpy |
| 数据库 | duckdb, sqlalchemy |
| 机器学习 | lightgbm, scikit-learn, torch |
| 强化学习 | stable-baselines3, gymnasium |
| 可视化 | plotly, matplotlib |
| API 服务 | fastapi, uvicorn |
| 任务调度 | apscheduler, celery |
| 配置管理 | pydantic-settings |
| 测试 | pytest |

### Rust
| 用途 | Crate |
|------|-------|
| Python 绑定 | pyo3, maturin |
| 数学计算 | ndarray, statrs |
| 并发 | rayon, tokio |
| 序列化 | serde |

### 基础设施
| 用途 | 工具 |
|------|------|
| 存储 | DuckDB（本地）/ PostgreSQL（生产） |
| 消息队列 | Redis（订单事件）|
| 监控 | Prometheus + Grafana |
| 日志 | structlog + Loki |

---

## 五、开发路线图

```
Phase 1（1-2个月）：基础骨架
  ✓ Data Layer（akshare接入 + DuckDB存储）
  ✓ 回测引擎（Python版，验证逻辑正确）
  ✓ 第一个可跑通的策略（A股多因子）

Phase 2（2-3个月）：性能与完整性
  ✓ Rust 重写回测引擎核心
  ✓ Risk Manager 完整实现
  ✓ 期货CTA策略
  ✓ Paper Trading（模拟实盘）

Phase 3（3-4个月）：实盘与监控
  ✓ XTP / CTP 实盘接入
  ✓ 同花顺 iFinD 数据替换
  ✓ Monitoring 完整上线
  ✓ Portfolio 归因分析
```
