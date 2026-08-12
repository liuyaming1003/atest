"""Default backtest parameters."""

from pathlib import Path

# Project root (atest/)
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data" / "raw"

# Symbol & period
# Default: 000001 (平安银行) — 深市主板，10 万资金可买整手。
# Universe: 沪A主板(60xxxx) / 深A主板(00xxxx)；不含创业板/科创板/北交所。
SYMBOL = "000001"
START_DATE = "2024-09-18"
END_DATE = "2025-12-31"

# Multi-stock compare defaults (all main-board, affordable with ~10万)
COMPARE_SYMBOLS = ("000001", "600000", "600036", "000002", "600887")

# Strategy: "auto" | "swing" | "dual_ma" | "cash"
STRATEGY = "auto"

# --- dual_ma ---
FAST_PERIOD = 5
SLOW_PERIOD = 20
BUY_WEIGHTS = (0.5, 0.3, 0.2)
BUY_DROP_PCT = 0.10
SELL_STEPS = (
    (0.20, 0.30),
    (0.30, 0.20),
)

# --- swing A：趋势过滤 + 回踩买入 + 移动止盈 ---
SWING_FAST = 20  # 回踩均线
SWING_SLOW = 30  # CLI 兼容保留
SWING_TREND = 60  # 趋势均线
SWING_PULLBACK_BAND = 0.02  # 贴近回踩均线 2% 内视为回踩
SWING_TRAIL_DD = 0.08  # 相对持仓后最高价回撤 8% 止盈/止损离场
SWING_TAKE_PROFIT = 0.12  # 相对成本 +12% 止盈（吃中间波段）
SWING_POSITION_PCT = 0.8

# --- 画像分流阈值 ---
PROFILE_LARGE_CAP_YI = 800.0  # 总市值 ≥ 800 亿视为大市值
PROFILE_LARGE_AMOUNT = 8.0e8  # 近20日均成交额 ≥ 8 亿（元）视作大盘活跃
PROFILE_HIGH_TURNOVER = 5.0  # 换手率 % 阈值
PROFILE_HIGH_VOLUME_RATIO = 1.8  # 无换手率时：量/中位数 ≥ 1.8 视作高换手
PROFILE_GRIND_RET_60 = -0.15  # 近60日跌超 15%
PROFILE_GRIND_BELOW_MA60 = 0.70  # 近60日至少 70% 时间在60日线下方
PROFILE_BLUECHIP_VOL = 0.025  # 日收益波动偏低 → 偏蓝筹
PROFILE_RS_STRONG = 0.05  # 相对沪深300 60日超额 ≥ 5%
PROFILE_RS_WEAK = -0.05  # 相对沪深300 60日超额 ≤ -5%

# Market filter: 沪深300 close > SMA(N) 才允许开仓/补仓
USE_MARKET_FILTER = True
MARKET_INDEX = "000300"  # 沪深300
MARKET_MA_PERIOD = 60

# Capital & costs (simplified A-share approximation)
INITIAL_CASH = 100_000.0
COMMISSION = 0.0005  # 万 5，买卖双边
STAMP_DUTY = 0.001  # stamp tax on sell only
MIN_COMMISSION = 5.0  # CNY floor per order side (simplified)

# Adjust: qfq = forward-adjusted
ADJUST = "qfq"
