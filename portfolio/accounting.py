"""
AccountingBook - 账簿
============================================================
功能：
  - 记录每日 NAV、持仓快照、现金余额
  - 记录所有成交流水（含成本拆分）
  - 计算 PnL（已实现/未实现/总）
  - 导出对账报表（与券商账单比对用）
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Optional

import pandas as pd

from core.models import Fill, OrderSide, Portfolio


@dataclass
class TradeRecord:
    """单笔交易记录（用于流水簿）"""
    datetime: datetime
    symbol: str
    side: str
    quantity: float
    price: float
    commission: float
    slippage: float
    gross_value: float
    net_cash_change: float       # 现金变化（买入为负，卖出为正）
    strategy_id: str = ""

    @classmethod
    def from_fill(cls, fill: Fill, strategy_id: str = "") -> "TradeRecord":
        sign = -1 if fill.side == OrderSide.BUY else 1
        return cls(
            datetime=fill.datetime,
            symbol=fill.symbol,
            side=fill.side.value,
            quantity=fill.quantity,
            price=fill.price,
            commission=fill.commission,
            slippage=fill.slippage,
            gross_value=fill.gross_value,
            net_cash_change=sign * fill.gross_value - fill.commission,
            strategy_id=strategy_id,
        )


@dataclass
class DailySnapshot:
    """每日账户快照"""
    datetime: datetime
    nav: float
    cash: float
    market_value: float
    daily_pnl: float
    cum_pnl: float
    n_positions: int
    positions: dict[str, dict] = field(default_factory=dict)  # symbol -> 持仓字段


class AccountingBook:
    """
    账簿：日终 snapshot + 交易流水。
    """

    def __init__(self, initial_cash: float):
        self.initial_cash = initial_cash
        self.trades: list[TradeRecord] = []
        self.snapshots: list[DailySnapshot] = []
        self._last_nav: float = initial_cash

    # ===== 记录 =====

    def record_fill(self, fill: Fill, strategy_id: str = "") -> None:
        """记录单笔成交"""
        self.trades.append(TradeRecord.from_fill(fill, strategy_id))

    def take_snapshot(self, dt: datetime, portfolio: Portfolio) -> None:
        """日终快照"""
        positions_dict = {
            sym: {
                "quantity": p.quantity,
                "avg_cost": p.avg_cost,
                "last_price": p.last_price,
                "market_value": p.market_value,
                "unrealized_pnl": p.unrealized_pnl,
                "realized_pnl": p.realized_pnl,
            }
            for sym, p in portfolio.positions.items()
        }

        snap = DailySnapshot(
            datetime=dt,
            nav=portfolio.nav,
            cash=portfolio.cash,
            market_value=portfolio.market_value,
            daily_pnl=portfolio.nav - self._last_nav,
            cum_pnl=portfolio.total_pnl,
            n_positions=len(portfolio.positions),
            positions=positions_dict,
        )
        self.snapshots.append(snap)
        self._last_nav = portfolio.nav

    # ===== 报表 =====

    def trades_df(self) -> pd.DataFrame:
        """全部交易流水"""
        if not self.trades:
            return pd.DataFrame()
        return pd.DataFrame([asdict(t) for t in self.trades])

    def daily_df(self) -> pd.DataFrame:
        """每日净值/PnL 表"""
        if not self.snapshots:
            return pd.DataFrame()
        rows = []
        for s in self.snapshots:
            rows.append({
                "datetime": s.datetime,
                "nav": s.nav,
                "cash": s.cash,
                "market_value": s.market_value,
                "daily_pnl": s.daily_pnl,
                "cum_pnl": s.cum_pnl,
                "n_positions": s.n_positions,
            })
        return pd.DataFrame(rows)

    def positions_history_df(self) -> pd.DataFrame:
        """所有日期×标的的持仓历史（long 格式）"""
        rows = []
        for snap in self.snapshots:
            for sym, info in snap.positions.items():
                rows.append({
                    "datetime": snap.datetime,
                    "symbol": sym,
                    **info,
                })
        return pd.DataFrame(rows)

    def turnover_summary(self) -> dict:
        """换手率统计"""
        df = self.trades_df()
        if df.empty:
            return {"total_turnover": 0, "avg_daily_turnover": 0}

        gross = df["gross_value"].sum()
        n_days = len(self.snapshots)
        return {
            "total_turnover": gross,
            "total_commission": df["commission"].sum(),
            "total_slippage": df["slippage"].sum(),
            "n_trades": len(df),
            "avg_daily_turnover": gross / n_days if n_days else 0,
        }

    def reconcile(self, broker_statement: pd.DataFrame) -> pd.DataFrame:
        """
        日终对账：与券商账单对比。
        broker_statement 应包含列: datetime, symbol, side, quantity, price
        返回有差异的记录。
        """
        local = self.trades_df()
        if local.empty:
            return pd.DataFrame()

        merge = local.merge(
            broker_statement,
            on=["datetime", "symbol", "side"],
            how="outer",
            suffixes=("_local", "_broker"),
            indicator=True,
        )
        # 标记差异
        merge["qty_diff"] = (
            merge.get("quantity_local", 0).fillna(0) -
            merge.get("quantity_broker", 0).fillna(0)
        )
        merge["price_diff"] = (
            merge.get("price_local", 0).fillna(0) -
            merge.get("price_broker", 0).fillna(0)
        )
        diff = merge[
            (merge["_merge"] != "both") |
            (merge["qty_diff"].abs() > 1e-6) |
            (merge["price_diff"].abs() > 1e-4)
        ]
        return diff

    def summary(self) -> dict:
        """整体摘要"""
        if not self.snapshots:
            return {}

        first = self.snapshots[0]
        last = self.snapshots[-1]
        total_ret = (last.nav - self.initial_cash) / self.initial_cash

        return {
            "initial_cash": self.initial_cash,
            "final_nav": last.nav,
            "total_return": total_ret,
            "total_pnl": last.nav - self.initial_cash,
            "n_days": len(self.snapshots),
            "n_trades": len(self.trades),
            **self.turnover_summary(),
        }
