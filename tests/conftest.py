import pytest
import sys
from pathlib import Path

# Add parent directory to path so we can import our modules
sys.path.insert(0, str(Path(__file__).parent.parent))

@pytest.fixture
def app():
    """Create and configure a test instance of the Flask app."""
    from app import app as flask_app
    flask_app.config['TESTING'] = True
    yield flask_app

@pytest.fixture
def client(app):
    """A test client for the app."""
    return app.test_client()

@pytest.fixture
def test_db(tmp_path, monkeypatch):
    """Create a test database with sample data."""
    import database
    import CONFIG

    monkeypatch.setattr(CONFIG, "db_dir", str(tmp_path / "db"))

    # Initialize fresh isolated database
    database.init_db()
    
    # Insert sample data
    sample_data = {
        "strategy_name": "TestStrategy",
        "timeframe": "1h",
        "timerange": "20200101-20250101",
        "stoploss": -0.1,
        "trailing_stop": False,
        "total_trades": 100,
        "winrate": 0.6,
        "profit_total": 0.5,
        "profit_total_pct": 50.0,
        "profit_factor": 2.5,
        "max_drawdown_abs": 100.0,
        "max_drawdown_account": 0.1,
        "sharpe": 2.0,
        "sortino": 2.5,
        "calmar": 3.0,
        "cagr": 0.8,
        "expectancy": 5.0,
        "json_file_path": "/test/path.json",
        "strategy_file_path": "/test/strat.py",
        "config_file_path": "/test/config.json"
    }
    
    database.insert_backtest_result(sample_data)

    # Additional rows to exercise Strategy League logic
    better_timeframe = sample_data.copy()
    better_timeframe.update({
        "timeframe": "4h",
        "total_trades": 120,
        "winrate": 0.65,
        "profit_total": 0.7,
        "profit_total_pct": 70.0,
        "profit_factor": 3.0,
        "max_drawdown_abs": 80.0,
        "max_drawdown_account": 0.08,
        "sharpe": 2.5,
        "sortino": 3.2,
        "calmar": 3.5,
        "cagr": 0.9,
        "expectancy": 6.0,
    })
    database.insert_backtest_result(better_timeframe)

    another_strategy = sample_data.copy()
    another_strategy.update({
        "strategy_name": "AnotherStrategy",
        "timeframe": "1d",
        "total_trades": 80,
        "winrate": 0.55,
        "profit_total": 0.4,
        "profit_total_pct": 40.0,
        "profit_factor": 2.0,
        "max_drawdown_abs": 120.0,
        "max_drawdown_account": 0.12,
        "sharpe": 1.8,
        "sortino": 2.1,
        "calmar": 2.5,
        "cagr": 0.6,
        "expectancy": 4.5,
    })
    database.insert_backtest_result(another_strategy)

    # Compute performance scores for all test rows
    database.calculate_and_update_scores()
    
    yield


@pytest.fixture
def private_redis(tmp_path):
    """Run Redis on a temporary Unix socket with persistence and TCP disabled."""
    import shutil
    import subprocess
    import time
    from redis import Redis

    if not shutil.which("redis-server"):
        pytest.skip("redis-server required")
    sock = tmp_path / "rq.sock"
    server = subprocess.Popen(["redis-server", "--port", "0", "--unixsocket", str(sock),
                               "--dir", str(tmp_path), "--save", "", "--appendonly", "no"],
                              stdout=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if sock.exists():
                break
            time.sleep(.02)
        redis = Redis(unix_socket_path=str(sock))
        assert redis.ping()
        yield redis
    finally:
        server.terminate()
        server.wait(timeout=5)
