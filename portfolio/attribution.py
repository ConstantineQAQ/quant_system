"""
PnL 归因分析
============================================================
拆解组合 PnL 的来源：
  - 按标的归因：哪些股票赚了/亏了
  - 按交易归因：交易性 PnL（买卖差价）vs 持仓性 PnL（持有期间价格变化）
  - 按时段归因：每月/季度收益贡献
"""
from __future__ import annotations

from typing import Optional

import pandas as pd


class PnLAttribution:
    """对账簿做归因分析"""

    def __init__(self, book):
        from portfolio.accounting import AccountingBook
        assert isinstance(book, AccountingBook)
        self.book = book

    # ===== 按标的归因 =====

    def by_symbol(self) -> pd.DataFrame:
        """
        每个标的的累计盈亏（包括已实现 + 未实现 + 手续费）
        """
        trades = self.book.trades_df()
        if trades.empty:
            return pd.DataFrame()

        # 已实现 PnL 估算：sell 收入 - buy 成本（按 symbol 聚合）
        trades = trades.copy()
        trades["signed_qty"] = trades.apply(
            lambda r: r["quantity"] if r["side"] == "buy" else -r["quantity"], axis=1
        )

        rows = []
        for sym, g in trades.groupby("symbol"):
            buys = g[g["side"] == "buy"]
            sells = g[g["side"] == "sell"]
            total_buy_cost = (buys["quantity"] * buys["price"]).sum()
            total_sell_revenue = (sells["quantity"] * sells["price"]).sum()
            net_qty = g["signed_qty"].sum()
            commission = g["commission"].sum()

            # 未平仓部分需要用最新快照的市值估算
            unrealized = 0.0
            if self.book.snapshots:
                last_snap = self.book.snapshots[-1]
                if sym in last_snap.positions:
                    unrealized = last_snap.positions[sym]["unrealized_pnl"]

            rows.append({
                "symbol": sym,
                "n_trades": len(g),
                "buy_qty": buys["quantity"].sum(),
                "sell_qty": sells["quantity"].sum(),
                "remaining_qty": net_qty,
                "buy_cost": total_buy_cost,
                "sell_revenue": total_sell_revenue,
                "commission": commission,
                "realized_pnl": total_sell_revenue - total_buy_cost - commission + (
                    net_qty * (last_snap.positions.get(sym, {}).get("avg_cost", 0)) if self.book.snapshots and sym in self.book.snapshots[-1].positions else 0
                ),
                "unrealized_pnl": unrealized,
            })
        df = pd.DataFrame(rows)
        df["total_pnl"] = df["realized_pnl"] + df["unrealized_pnl"]
        return df.sort_values("total_pnl", ascending=False).reset_index(drop=True)

    # ===== 按月归因 =====

    def by_month(self) -> pd.DataFrame:
        """月度收益"""
        df = self.book.daily_df()
        if df.empty:
            return pd.DataFrame()
        df = df.copy()
        df["datetime"] = pd.to_datetime(df["datetime"])
        df = df.set_index("datetime").sort_index()

        monthly = df.resample("ME").last()
        monthly["monthly_return"] = monthly["nav"].pct_change()
        monthly.loc[monthly.index[0], "monthly_return"] = (
            monthly["nav"].iloc[0] / self.book.initial_cash - 1
        )
        return monthly[["nav", "monthly_return", "n_positions"]].reset_index()

    # ===== 按交易类型归因 =====

    def by_trade_type(self) -> dict:
        """
        拆分 PnL 来源：
        - trading_pnl: 交易性盈亏（来自买卖差价）
        - holding_pnl: 持有性盈亏（来自持仓估值变化）
        - cost: 总手续费 + 滑点损失
        """
        df = self.book.daily_df()
        if df.empty:
            return {}

        total_pnl = df["nav"].iloc[-1] - self.book.initial_cash
        ts = self.book.turnover_summary()
        cost = ts["total_commission"] + ts["total_slippage"]

        return {
            "total_pnl": total_pnl,
            "transaction_cost": cost,
            "gross_pnl": total_pnl + cost,
            "n_trades": ts["n_trades"],
            "turnover": ts["total_turnover"],
        }
