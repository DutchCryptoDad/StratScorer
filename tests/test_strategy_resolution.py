import errno
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

import CONFIG
import freqtrade_strategy_probe
import strategy_resolver
from strategy_resolver import (
    RESULT_PREFIX,
    StrategyResolutionError,
    resolve_strategies,
    resolve_strategy,
)


def _manifest(source: Path, **overrides):
    data = {
        "schema_version": "stratscorer.strategy-resolution.v1",
        "resolver": "freqtrade.StrategyResolver",
        "resolver_version": "2026.8",
        "strategy_name": "InheritedStrategy",
        "strategy_file": str(source),
        "strategy_source_hash": "a" * 64,
        "config_file": "/opt/user_data/futures.json",
        "config_hash": "b" * 64,
        "effective_market_type": "futures",
        "can_short": True,
        "timeframe": "15m",
        "trailing_stop": False,
        "informative_timeframes": ["1h", "4h"],
        "has_informative": True,
        "protections": [],
        "stoploss": -0.1,
    }
    data.update(overrides)
    return data


def _configure_runtime(monkeypatch, tmp_path):
    strategies = tmp_path / "strategies"
    strategies.mkdir()
    source = strategies / "InheritedStrategy.py"
    source.write_text("class InheritedStrategy(BaseStrategy):\n    pass\n")
    ft_python = tmp_path / "freqtrade" / ".venv" / "bin" / "python"
    ft_python.parent.mkdir(parents=True)
    ft_python.write_text("fake executable")
    monkeypatch.setattr(CONFIG, "strategies_dir", str(strategies))
    monkeypatch.setattr(CONFIG, "ft_dir", str(tmp_path / "freqtrade"))
    monkeypatch.setattr(CONFIG, "spot_cfg", str(tmp_path / "spot.json"))
    monkeypatch.setattr(CONFIG, "futures_cfg", str(tmp_path / "futures.json"))
    return source


def test_resolver_accepts_authoritative_inherited_decorated_manifest(monkeypatch, tmp_path):
    source = _configure_runtime(monkeypatch, tmp_path)
    manifest = _manifest(source)

    def runner(command):
        assert command[command.index("--strategy") + 1] == "InheritedStrategy.py"
        payload = RESULT_PREFIX + json.dumps({"ok": True, "manifest": manifest})
        return subprocess.CompletedProcess(command, 0, payload + "\n", "")

    resolved = resolve_strategy("InheritedStrategy.py", runner=runner)
    assert resolved["strategy_name"] == "InheritedStrategy"
    assert resolved["effective_market_type"] == "futures"
    assert resolved["informative_timeframes"] == ["1h", "4h"]


def test_batch_resolver_uses_one_helper_process_for_multiple_strategies(monkeypatch, tmp_path):
    source = _configure_runtime(monkeypatch, tmp_path)
    second_source = source.with_name("SecondStrategy.py")
    second_source.write_text("class SecondStrategy(BaseStrategy):\n    pass\n")
    first_manifest = _manifest(source)
    second_manifest = _manifest(
        second_source,
        strategy_name="SecondStrategy",
        strategy_source_hash="c" * 64,
    )

    def runner(command):
        strategy_args = [
            command[index + 1]
            for index, value in enumerate(command)
            if value == "--strategy"
        ]
        assert strategy_args == ["InheritedStrategy", "SecondStrategy.py"]
        payload = RESULT_PREFIX + json.dumps({
            "ok": True,
            "manifests": {
                "InheritedStrategy": first_manifest,
                "SecondStrategy.py": second_manifest,
            },
        })
        return subprocess.CompletedProcess(command, 0, payload + "\n", "")

    resolved = resolve_strategies(["InheritedStrategy", "SecondStrategy.py"], runner=runner)

    assert [item["strategy_name"] for item in resolved] == [
        "InheritedStrategy",
        "SecondStrategy",
    ]


@pytest.mark.parametrize("value", ["../Escape.py", "/tmp/Escape.py", "bad-name", "A*.py", "x/y.py"])
def test_resolver_rejects_paths_and_non_identifiers_before_execution(monkeypatch, tmp_path, value):
    _configure_runtime(monkeypatch, tmp_path)
    with pytest.raises(StrategyResolutionError, match="paths are not allowed"):
        resolve_strategy(value, runner=lambda _command: pytest.fail("runner must not execute"))


def test_resolver_rejects_unknown_or_ambiguous_freqtrade_result(monkeypatch, tmp_path):
    _configure_runtime(monkeypatch, tmp_path)

    def runner(command):
        payload = RESULT_PREFIX + json.dumps({
            "ok": False,
            "error": "ValueError: Ambiguous strategy selection: First, Second",
        })
        return subprocess.CompletedProcess(command, 2, payload + "\n", "")

    with pytest.raises(StrategyResolutionError, match="Ambiguous strategy"):
        resolve_strategy("Ambiguous.py", runner=runner)


def test_resolver_rejects_manifest_outside_approved_directory(monkeypatch, tmp_path):
    source = _configure_runtime(monkeypatch, tmp_path)
    manifest = _manifest(source, strategy_file=str(tmp_path / "outside.py"))

    def runner(command):
        payload = RESULT_PREFIX + json.dumps({"ok": True, "manifest": manifest})
        return subprocess.CompletedProcess(command, 0, payload + "\n", "")

    with pytest.raises(StrategyResolutionError, match="escaped"):
        resolve_strategy("InheritedStrategy", runner=runner)


@pytest.mark.parametrize("file_logging", [False, True])
def test_resolver_runs_strategy_logging_in_temporary_directory(monkeypatch, tmp_path, file_logging):
    """Relative logging works during resolution and leaves no temporary log behind."""
    source = _configure_runtime(monkeypatch, tmp_path)
    source.write_text(
        "import logging\n"
        "logger = logging.getLogger(__name__)\n"
        + ("logger.addHandler(logging.FileHandler('relative.log'))\n" if file_logging else "")
    )
    run = subprocess.run
    working_dirs = []

    def run_probe(command, **kwargs):
        working_dir = Path(kwargs["cwd"])
        working_dirs.append(working_dir)
        assert working_dir.stat().st_mode & 0o077 == 0
        assert working_dir != Path.cwd()
        payload = RESULT_PREFIX + json.dumps({"ok": True, "manifest": _manifest(source)})
        completed = run(
            [sys.executable, "-B", "-c",
             f"import runpy; runpy.run_path({str(source)!r}); print({payload!r})"],
            **kwargs,
        )
        assert completed.returncode == 0, completed.stderr
        assert (working_dir / "relative.log").exists() == file_logging
        return completed

    monkeypatch.setattr(strategy_resolver.subprocess, "run", run_probe)
    assert resolve_strategy(source.name)["strategy_name"] == "InheritedStrategy"
    assert len(working_dirs) == 1
    assert not working_dirs[0].exists()
    assert not (source.parent / "relative.log").exists()


def test_probe_reports_import_file_access_failure(monkeypatch, tmp_path, capsys):
    """A blocked file write gives logging guidance and records the path separately."""
    source = _configure_runtime(monkeypatch, tmp_path)
    blocked_path = str(tmp_path / "read-only" / "relative.log")

    def blocked_import(*args):
        raise OSError(errno.EROFS, "Read-only file system", blocked_path)

    monkeypatch.setattr(freqtrade_strategy_probe, "_candidate", blocked_import)
    # Freqtrade lives in a separate virtual environment from the web app.
    for name, attribute in (("freqtrade.resolvers", "StrategyResolver"), ("freqtrade.strategy", "IStrategy")):
        module = ModuleType(name)
        setattr(module, attribute, object())
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "argv", strategy_resolver._resolver_command([source.name])[1:])
    assert freqtrade_strategy_probe.main() == 2

    payload = json.loads(capsys.readouterr().out.removeprefix(RESULT_PREFIX))
    assert payload["error_code"] == "strategy_file_access"
    assert "during import" in payload["error"]
    assert "logging.getLogger(__name__)" in payload["error"]
    assert blocked_path not in payload["error"]
    assert payload["diagnostic"]["path"] == blocked_path


def test_probe_supplies_user_directory_before_freqtrade_initializes_it(monkeypatch, tmp_path):
    """Override stale user_data_dir values before Freqtrade loads the config."""
    user_data = tmp_path / "user_data"
    strategies = user_data / "strategies"
    config_file = str(tmp_path / "spot.json")
    runmode = object()
    config_module = ModuleType("freqtrade.configuration")
    enums_module = ModuleType("freqtrade.enums")

    class Configuration:
        def __init__(self, args, mode):
            assert args == {"config": [config_file], "user_data_dir": str(user_data)}
            assert mode is runmode

        def get_config(self):
            return {"user_data_dir": user_data}

    config_module.Configuration = Configuration
    enums_module.RunMode = type("RunMode", (), {"OTHER": runmode})
    monkeypatch.setitem(sys.modules, "freqtrade.configuration", config_module)
    monkeypatch.setitem(sys.modules, "freqtrade.enums", enums_module)

    config = freqtrade_strategy_probe._config(config_file, strategies, "SampleStrategy", user_data)

    assert config["user_data_dir"] == user_data
    assert config["strategy_path"] == str(strategies)
    assert config["strategy"] == "SampleStrategy"


def test_empty_informative_stub_preserves_requested_timeframes(monkeypatch, tmp_path):
    """SampleStrategy supplies an empty example hook, not a higher timeframe."""
    from argparse import Namespace

    class Base:
        def informative_pairs(self):
            return []

    class Sample(Base):
        can_short = trailing_stop = False
        timeframe = "1h"
        minimal_roi = {}
        stoploss = -0.1

        def informative_pairs(self):
            """Example hook."""
            return []

    class EmptyTuple(Sample):
        def informative_pairs(self):
            return ()

    class RealPairs(Sample):
        def informative_pairs(self):
            return [("BTC/USDT", "4h")]

    class NeedsProvider(Sample):
        def informative_pairs(self):
            raise RuntimeError("No data provider yet")

    class Dynamic(Sample):
        def informative_pairs(self):
            return getattr(self, "pairs", [])

    class Resolver:
        load_strategy = staticmethod(lambda config: config())

    for name, attr, value in (("freqtrade.resolvers", "StrategyResolver", Resolver),
                              ("freqtrade.strategy", "IStrategy", Base)):
        module = ModuleType(name)
        setattr(module, attr, value)
        monkeypatch.setitem(sys.modules, name, module)
    source = tmp_path / "example.py"
    source.touch()
    args = Namespace(strategies_dir=tmp_path, user_data_dir=tmp_path, spot_config=source)
    probe = freqtrade_strategy_probe
    monkeypatch.setattr(probe, "version", lambda _: "test")
    monkeypatch.setattr(probe, "_candidate", lambda name, _: dict(
        name=name, location=source, **{"class": Sample}))
    for cls, expected in ((Sample, False), (EmptyTuple, False), (RealPairs, True),
                          (NeedsProvider, True), (Dynamic, True)):
        monkeypatch.setattr(probe, "_config", lambda *args: cls)
        result = probe.build_manifest(args, cls.__name__)
        assert result["custom_informative_method"]
        assert result["has_informative"] is expected
