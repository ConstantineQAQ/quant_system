"""
网络诊断脚本 - 测试 akshare 的几个常用接口能否连通
用法：python3 diagnose_network.py
"""
from __future__ import annotations

import sys
import time
import traceback


def test(name: str, fn, timeout_hint: str = ""):
    print(f"\n{'='*60}")
    print(f"  测试: {name}  {timeout_hint}")
    print(f"{'='*60}")
    t0 = time.time()
    try:
        df = fn()
        cost = time.time() - t0
        if df is None:
            print(f"  ✗ 返回 None  ({cost:.1f}s)")
            return False
        if hasattr(df, 'empty') and df.empty:
            print(f"  ✗ 返回空 DataFrame  ({cost:.1f}s)")
            return False
        print(f"  ✓ 成功  ({cost:.1f}s)  shape={df.shape}")
        print(f"  前2行:\n{df.head(2)}")
        return True
    except Exception as e:
        cost = time.time() - t0
        print(f"  ✗ 异常 ({cost:.1f}s): {type(e).__name__}: {e}")
        return False


def main():
    print("\nakshare 网络诊断")
    print("="*60)

    try:
        import akshare as ak
        print(f"akshare 版本: {ak.__version__}")
    except Exception as e:
        print(f"akshare 导入失败: {e}")
        sys.exit(1)

    results = {}

    # 1. 测试基础网络（不依赖 akshare）
    print(f"\n{'='*60}")
    print("  测试: 基础网络（baidu.com）")
    print(f"{'='*60}")
    try:
        import urllib.request
        t0 = time.time()
        with urllib.request.urlopen("https://www.baidu.com", timeout=5) as r:
            print(f"  ✓ 百度可访问 ({time.time()-t0:.1f}s)")
    except Exception as e:
        print(f"  ✗ 基础网络异常: {e}")
        print("  → 请检查网络/代理设置")
        return

    # 2. 测试东方财富 - 股票日K（最常用）
    results["东方财富股票日K"] = test(
        "东方财富 stock_zh_a_hist (600519)",
        lambda: ak.stock_zh_a_hist(symbol="600519", period="daily",
                                    start_date="20230101", end_date="20230110", adjust="qfq")
    )

    # 3. 测试新浪 - 股票日K
    results["新浪股票日K"] = test(
        "新浪 stock_zh_a_daily (sh600519)",
        lambda: ak.stock_zh_a_daily(symbol="sh600519",
                                     start_date="20230101", end_date="20230110", adjust="qfq")
    )

    # 4. 测试腾讯 - 股票日K
    try:
        results["腾讯股票日K"] = test(
            "腾讯 stock_zh_a_hist_tx (sh600519)",
            lambda: ak.stock_zh_a_hist_tx(symbol="sh600519",
                                           start_date="20230101", end_date="20230110", adjust="qfq")
        )
    except AttributeError:
        print("\n  腾讯接口 stock_zh_a_hist_tx 在你的 akshare 版本中不存在，跳过")

    # 5. 测试沪深300成分股
    results["沪深300成分股"] = test(
        "中证 index_stock_cons_weight_csindex",
        lambda: ak.index_stock_cons_weight_csindex(symbol="000300")
    )

    # 6. 测试指数日K
    results["沪深300指数日K"] = test(
        "东方财富 index_zh_a_hist (000300)",
        lambda: ak.index_zh_a_hist(symbol="000300", period="daily",
                                    start_date="20230101", end_date="20230110")
    )

    # 7. 测试 A股代码列表
    results["A股代码列表"] = test(
        "东方财富 stock_info_a_code_name",
        lambda: ak.stock_info_a_code_name()
    )

    # 汇总
    print(f"\n\n{'='*60}")
    print("  诊断结果汇总")
    print(f"{'='*60}")
    for name, ok in results.items():
        mark = "✓" if ok else "✗"
        print(f"  {mark}  {name}")

    ok_count = sum(1 for v in results.values() if v)
    print(f"\n  {ok_count}/{len(results)} 个接口可用")

    if ok_count == 0:
        print("\n  ⚠ 全部接口不通，可能原因：")
        print("    1. 网络代理/VPN 干扰（如开了科学上网，试试关掉）")
        print("    2. 公司/学校网络封锁了财经数据源")
        print("    3. akshare 版本过旧（pip install -U akshare）")
        print("    4. 短时间请求过多被临时封 IP（等 5-10 分钟）")
    elif results.get("新浪股票日K") and not results.get("东方财富股票日K"):
        print("\n  → 东方财富接口不通，建议改用新浪数据源")


if __name__ == "__main__":
    main()
