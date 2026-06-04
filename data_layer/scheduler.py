"""
数据下载调度器 - 命令行批量拉取数据

用法：
    # 拉取单个标的
    python -m data_layer.scheduler --symbols 000300.SH --start 2020-01-01

    # 拉取多个标的（逗号分隔）
    python -m data_layer.scheduler --symbols 600519.SH,000858.SZ,000300.SH --start 2020-01-01

    # 拉取沪深300全部成分股
    python -m data_layer.scheduler --hs300 --start 2020-01-01

    # 指定结束日期
    python -m data_layer.scheduler --symbols 600519.SH --start 2020-01-01 --end 2023-12-31

    # 启用定时模式（每日收盘后自动更新）
    python -m data_layer.scheduler --hs300 --daemon --time "16:30"
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

# 允许从项目根目录直接运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from data_layer.provider import DataProvider


def parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def download_once(
    symbols: list[str],
    start: date,
    end: date,
    freq: str = "1d",
    adjust: str = "qfq",
) -> None:
    """一次性批量下载"""
    logger.info(f"开始下载 {len(symbols)} 只标的: [{start} ~ {end}] freq={freq}")
    with DataProvider() as provider:
        provider.get_bars_batch(
            symbols=symbols,
            start=start,
            end=end,
            freq=freq,
            adjust=adjust,
            auto_download=True,
            show_progress=True,
        )

        # 统计
        available = provider.store.get_available_symbols()
        logger.info(f"下载完成，本地已有数据的标的数: {len(available)}")


def run_daemon(symbols: list[str], schedule_time: str, freq: str, adjust: str) -> None:
    """定时模式：每天指定时间执行一次增量下载"""
    try:
        from apscheduler.schedulers.blocking import BlockingScheduler
    except ImportError:
        logger.error("需要安装 apscheduler: pip install apscheduler")
        sys.exit(1)

    hour, minute = map(int, schedule_time.split(":"))
    scheduler = BlockingScheduler()

    def job():
        today = date.today()
        # 从 1 年前开始（让 DataProvider 自动判断增量）
        start = date(today.year - 1, today.month, today.day)
        logger.info(f"[定时任务] {datetime.now()} 开始增量下载")
        try:
            download_once(symbols, start, today, freq, adjust)
        except Exception as e:
            logger.exception(f"定时任务失败: {e}")

    scheduler.add_job(job, "cron", hour=hour, minute=minute)
    logger.info(f"定时调度已启动，每日 {schedule_time} 执行")
    logger.info(f"标的列表: {len(symbols)} 只")
    logger.info("Ctrl+C 退出")

    # 启动时立即跑一次
    job()

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("调度器已停止")


def main():
    parser = argparse.ArgumentParser(
        description="量化数据下载调度器",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default="",
        help="标的列表（逗号分隔），例如 600519.SH,000858.SZ",
    )
    parser.add_argument(
        "--hs300",
        action="store_true",
        help="自动获取并下载沪深300全部成分股",
    )
    parser.add_argument(
        "--start",
        type=parse_date,
        required=True,
        help="起始日期 YYYY-MM-DD",
    )
    parser.add_argument(
        "--end",
        type=parse_date,
        default=date.today(),
        help="结束日期 YYYY-MM-DD（默认今天）",
    )
    parser.add_argument(
        "--freq",
        type=str,
        default="1d",
        choices=["1d"],
        help="频率（当前仅支持日频）",
    )
    parser.add_argument(
        "--adjust",
        type=str,
        default="qfq",
        choices=["qfq", "hfq", "none"],
        help="复权方式：qfq(前复权) / hfq(后复权) / none",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="启用定时模式，每日自动增量更新",
    )
    parser.add_argument(
        "--time",
        type=str,
        default="16:30",
        help="定时模式的每日触发时间 HH:MM（默认收盘后 16:30）",
    )

    args = parser.parse_args()

    # 确定标的列表
    symbols: list[str] = []
    if args.hs300:
        logger.info("正在获取沪深300成分股列表...")
        with DataProvider() as provider:
            symbols = provider.get_hs300_symbols()
        logger.info(f"获取到 {len(symbols)} 只成分股")
    elif args.symbols:
        symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    else:
        parser.error("必须指定 --symbols 或 --hs300")

    if not symbols:
        logger.error("标的列表为空，退出")
        sys.exit(1)

    if args.daemon:
        run_daemon(symbols, args.time, args.freq, args.adjust)
    else:
        download_once(symbols, args.start, args.end, args.freq, args.adjust)


if __name__ == "__main__":
    main()
