# CONFIG.py

import json
import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

import web_settings

# Direct launches follow systemd defaults, with explicit process overrides first.
for _filename in ("runtime.env", "environment"):
    _path = Path(__file__).resolve().parent / "deployment/config" / _filename
    for _name, _value in dotenv_values(_path, interpolate=False).items():
        if _name in {"REDIS_HOST", "REDIS_PORT", "REDIS_DB", "WEB_HOST", "WEB_PORT", "WEB_LAN_ACCESS"} and _value:
            os.environ.setdefault(_name, _value)
load_dotenv()

# Timeframes to backtest on
bt_tf = ["1d", "4h", "1h", "30m", "15m", "5m"]

# Backtest timerange
bt_tr = "20170101-20250101"

# Timeframe detail (intra-candle simulation)
use_timeframe_detail = False  # Set to False to disable timeframe-detail
timeframe_detail = "5m"      # Timeframe for intra-candle simulation

# Data download timerange (for downloading historical data)
data_download_timerange = "20170101-"  # Download from Jan 1, 2017 to current date

# Strategy analysis timeranges
lookahead_analysis_timerange = "20250101-20250601"  # Timerange for lookahead analysis
recursive_analysis_timerange = "20250101-20250601"  # Timerange for recursive analysis
strategy_analysis_timeframe = "15m"  # Timeframe for strategy analysis

# Exchange
crypto_exch = "binance"

# Freqtrade installation directory
ft_dir = "/opt/freqtrade"

# User data directory
user_data_dir = "/opt/user_data"

freqtrade_results_dir = f"{user_data_dir}/backtest_results"

data_dir = f"{user_data_dir}/data" # Backtest data directory
strategies_dir = f"{user_data_dir}/strategies/stratscorertested/" # Strategies directory
spot_cfg = f"{user_data_dir}/spot2026_config.json"
futures_cfg = f"{user_data_dir}/futures2026_config.json"

# Stratscorer directories
ss26_dir = "/opt/ss26"

db_dir = os.getenv("STRATSCORER_DB_DIR", f"{ss26_dir}/data")
trade_data_jsons_dir = f"{ss26_dir}/trade_data_jsons" # Directory for storing the backtest jsons
strategy_and_config_dir = f"{ss26_dir}/strategy_and_config_files" # Directory for storing the strategy and config files
logs_dir = f"{ss26_dir}/logs" # Logs directory for permanent backtest execution logs
retired_strategies_dir = f"{strategies_dir.rstrip('/')}/retired" # Recoverable strategy retirement area
btc_benchmark_file = str(Path(__file__).resolve().parent / "btc-data" / "BTC_USDT-1d.feather")  # Optional checkout fallback
btc_additional_halving_dates = []  # Confirmed UTC dates after the bundled halving history

# Web server configuration
web_host = "127.0.0.1"
web_port = 5000

# Redis configuration
redis_host = "127.0.0.1"
redis_port = 16379
redis_db = 0

# Backtest resource safety.
backtest_max_memory_mib = int(os.getenv("BACKTEST_MAX_MEMORY_MIB", "12288"))
backtest_host_memory_reserve_mib = int(os.getenv("BACKTEST_HOST_MEMORY_RESERVE_MIB", "4096"))
backtest_memory_sample_seconds = float(os.getenv("BACKTEST_MEMORY_SAMPLE_SECONDS", "1"))
backtest_memory_breach_samples = int(os.getenv("BACKTEST_MEMORY_BREACH_SAMPLES", "3"))
backtest_terminate_grace_seconds = float(os.getenv("BACKTEST_TERMINATE_GRACE_SECONDS", "10"))
stale_batch_min_age_seconds = int(os.getenv("STALE_BATCH_MIN_AGE_SECONDS", "600"))

# Active config to use for backtesting (Select spot_cfg or futures_cfg)
# You can change this to spot_cfg if needed
config_path = futures_cfg

# List of strategies to backtest.
# If empty, the script can be configured to run all or you can manually add names here.
# Example: strategies_list = ["MyStrategy", "AnotherStrategy"]
strategies_list = []

# Patterns to detect usage of informative timeframes in strategy files
# If any of these are found, the backtest will run once using the strategy's defined timeframe
# instead of iterating through bt_tf.
informative_patterns = [
   "inf_timeframes",
   "@informative",
   "informative_1h_indicators",
#    "informative_pairs"
]

# Discord webhook URL for sending backtest results
discord_webhook_url = os.getenv('DISCORD_WEBHOOK_URL', '')

# RQ deadlines for the orchestrator and each multi-timeframe strategy item.
batch_job_timeout = "24h"
batch_item_job_timeout = "24h"

# Only trusted host operators may edit this legacy Python override.
config_override_file = Path(db_dir) / "CONFIG.local.py"
if config_override_file.is_file():
    exec(compile(config_override_file.read_text(encoding="utf-8"), str(config_override_file), "exec"))

# Keep the database path aligned with the systemd migration checks.
db_dir = str(config_override_file.parent)
# Web edits are data only. Transport settings belong to the service environment.
settings_file = Path(db_dir) / "backtest-settings.json"
if settings_file.is_file():
    globals().update(web_settings.validate(json.loads(settings_file.read_text())))
redis_host = os.getenv("REDIS_HOST", "127.0.0.1")
redis_port = int(os.getenv("REDIS_PORT", "16379"))
redis_db = int(os.getenv("REDIS_DB", "0"))
web_host = os.getenv("WEB_HOST", "127.0.0.1")
