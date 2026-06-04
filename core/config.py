"""全局配置 - 通过 pydantic-settings 支持环境变量和 yaml 覆盖"""
from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data_store"
LOG_DIR = PROJECT_ROOT / "logs"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QUANT_",
        env_file=".env",
        extra="ignore",
    )

    # 路径配置
    data_dir: Path = DATA_DIR
    log_dir: Path = LOG_DIR
    db_path: Path = DATA_DIR / "market.duckdb"

    # 数据源
    tushare_token: str = Field(default="", description="TuShare token")
    ths_username: str = Field(default="", description="同花顺 iFinD 用户名")
    ths_password: str = Field(default="", description="同花顺 iFinD 密码")

    # 回测默认参数
    initial_cash: float = 1_000_000.0
    commission_rate: float = 0.0003          # 万3
    stamp_tax: float = 0.001                 # 千1，卖出收
    slippage_bps: float = 5.0                # 5个基点滑点
    min_commission: float = 5.0              # A股最低5元

    # 风控默认
    max_position_per_symbol: float = 0.10    # 单票最大10%
    max_daily_loss: float = 0.02             # 单日最大亏损2%
    max_drawdown: float = 0.15               # 最大回撤15%

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_dirs()
