# atest — A 股「数据 → 回测」骨架

## 主板台账 (60/00，不含中小板 002)

```bash
# 1) 拉取沪A/深A主板（60xxxx + 000/001/003…，排除 002 中小板）
python run_universe.py --sync-list

# 2) 扫描 data/raw，标记「已获取/未获取」，计算相对大盘收益
python run_universe.py --refresh --rs-start 2024-09-18 --rs-end 2025-12-31

# 3) 导出表格 + 查看摘要
python run_universe.py --export --show
```

| 文件 | 说明 |
|------|------|
| `data/universe/a_shares.csv` | 主板台账（Excel 可开） |
| `data/universe/table.html` | 可搜索表格（浏览器打开） |
| `data/universe/table_ready.md` | 仅「已获取/已回测」Markdown |
| `data/universe/trades/{code}.json` | 回测买卖明细 |

台账字段：`has_data`（已获取/未获取）、`rs_label`（跑赢/跑输）、`backtested`（已回测/未回测）、`bt_return_pct`、成交文件。

回测后会自动把该股票标成「已回测」，并写入买卖时间/价格/收益：

```bash
python run_backtest.py --code 600036
```

## 策略分流（`--strategy auto`）

见 `src/stock_profile.py`。数据差量缓存见 `data/raw/{code}.csv`。
