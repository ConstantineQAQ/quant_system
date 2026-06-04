# AI 量化交易系统 - Phase 1

> Python + Rust 混合架构的多资产量化交易系统  
> 当前阶段：基础骨架（Data Layer + Backtest + Demo 策略）

## 快速开始

### 1. 安装依赖

```bash
pip install -e .                    # 基础依赖
pip install -e ".[research,dev]"    # 含研究和开发工具
```

### 2. 拉取数据

```bash
python -m data_layer.scheduler --symbols 000300.SH --start 2020-01-01
```

### 3. 运行 Demo 策略

```bash
python -m strategy.demo_momentum
```

## 项目结构

```
core/             共享数据模型（Bar/Order/Position/Event）
data_layer/       数据获取与存储（AKShare + DuckDB）
research/         因子库与模型训练
backtest/         事件驱动回测引擎
strategy/         策略实现
risk_manager/     风险管理
execution/        订单执行
portfolio/        组合记账
monitoring/       监控报警
configs/          配置文件
```

## Phase 1 进度

- [x] 项目骨架
- [x] Core 数据模型
- [x] Data Layer（akshare + DuckDB）
- [x] Backtest 引擎（Python版）
- [x] Demo 多因子动量策略
- [ ] Rust 加速核心（Phase 2）

## 架构文档

详见 [ARCHITECTURE.md](./ARCHITECTURE.md)
