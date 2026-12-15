"""First installation without touching host services or credentials."""

import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

from dotenv import dotenv_values
import pytest

from deployment import setup_wizard as wizard


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """Provide an isolated Freqtrade layout and service identity."""
    for name in ("data", "deployment/config", "ud/data", "ud/strategies/stratscorertested",
                 "ft/.venv/bin", "ft/freqtrade/templates"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "ft/.venv/bin/freqtrade").touch()
    (tmp_path / "ft/freqtrade/templates/sample_strategy.py").write_text("class SampleStrategy: pass")
    monkeypatch.setattr(wizard, "ROOT", tmp_path)
    monkeypatch.setattr(wizard, "USER_DATA", tmp_path / "ud")
    monkeypatch.setattr(wizard, "FREQTRADE", tmp_path / "ft")
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _: SimpleNamespace(
        pw_uid=os.getuid(), pw_gid=os.getgid()))
    monkeypatch.setenv("WEB_HOST", "127.0.0.1")
    return tmp_path


def answers(monkeypatch, *items):
    """Fail on any unexpected question."""
    prompts = iter(items)
    monkeypatch.setattr("builtins.input", lambda _: next(prompts))


@pytest.mark.parametrize("reply,host", [("", "127.0.0.1"), ("2\ny", "127.0.0.1"),
                                       ("2\nLAN", "0.0.0.0"), ("9\n1", "127.0.0.1")])
def test_access_requires_explicit_confirmation(tmp_path, reply, host):
    """LAN requires an affirmative confirmation after the warning."""
    installer = Path(__file__).resolve().parents[1] / "deployment/install.sh"
    result = subprocess.run(["bash", "-ec", 'source "$1"; INSTALL_DIR=$2; choose_access; echo "$WEB_HOST"',
                             "bash", str(installer), str(tmp_path)], input=reply + "\n",
                            capture_output=True, text=True, check=True)
    assert result.stdout.splitlines()[-1] == host
    if reply.startswith("2"):
        assert "WARNING!" in result.stdout


@pytest.mark.parametrize("number,name", [("2", "OPENAI"), ("3", "ANTHROPIC"),
                                         ("4", "OPENROUTER"), ("5", "OLLAMA")])
def test_models_and_discord(fresh, monkeypatch, capsys, number, name):
    """Validate hidden input, exact provider selection and file permissions."""
    answers(monkeypatch, number, "bad\nINJECT=1", "demo/model:1", "yes", "no", "n")
    url = "https://discord.com/api/" + "webhooks/123/" + "x" * 20
    example = "fixture-value"
    hidden = iter(["bad\nINJECT=1", example, "invalid", url])
    monkeypatch.setattr(wizard.getpass, "getpass", lambda _: next(hidden))
    wizard.main()
    values = dotenv_values(fresh / ".env")
    assert values["AI_PROVIDER"] == ("local" if number == "5" else name.lower())
    assert values[name + "_MODEL"] == "demo/model:1"
    assert values[name + "_API_KEY"] == example
    assert values["DISCORD_ENABLED"] == "true" and values["DISCORD_WEBHOOK_URL"] == url
    assert "INJECT" not in values
    assert (fresh / ".env").stat().st_mode & 0o777 == 0o640
    out = capsys.readouterr()
    assert url not in str(out) and example not in str(out)


@pytest.mark.parametrize("mode", ["", "6"])
def test_default_and_other(fresh, monkeypatch, capsys, mode):
    """Disabled and Other need no credentials or network."""
    answers(monkeypatch, mode, "", "n", "n")
    wizard.main()
    assert dotenv_values(fresh / ".env") == {
        "AI_PROVIDER": "disabled", "AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS": "false"}
    assert not (fresh / "deployment/config/runtime.env").exists()
    if mode:
        assert "README.md" in capsys.readouterr().out


@pytest.mark.parametrize("outcome", ["yes", "no", "failed", "empty"])
def test_sample(fresh, monkeypatch, capsys, outcome):
    """Validate both profiles, opt-in and incomplete market data handling."""
    monkeypatch.setenv("WEB_HOST", "0.0.0.0")
    answers(monkeypatch, "", "", "", "n" if outcome == "no" else "y", "n")
    calls = []

    def simulate(command, **kwargs):
        assert command[:4] == ["runuser", "-u", "stratscorer", "--"]
        calls.append(command[5])
        if command[5] == "download-data":
            assert "20231101-20240401" in command
            if outcome == "yes":
                directory = fresh / "ud/data/binance"
                directory.mkdir()
                for tf in ["5m", "1h"]:
                    (directory / f"BTC_USDT-{tf}.feather").write_bytes(b"fixture")
            if outcome == "failed":
                raise subprocess.TimeoutExpired(command, 300)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(wizard.subprocess, "run", simulate)
    wizard.main()
    assert calls == ["show-config"] * 2 + ([] if outcome == "no" else ["download-data"])
    assert (fresh / "deployment/config/runtime.env").read_text() == "WEB_HOST=0.0.0.0\n"
    for market in ("spot", "futures"):
        cfg = json.loads((fresh / f"ud/{market}2026_config.json").read_text())
        assert cfg["dry_run"] and cfg["trading_mode"] == market and cfg["dry_run_wallet"] == 1000
        assert set(cfg["exchange"]) == {"name", "pair_whitelist", "pair_blacklist"}
    assert "20240101-20240401" in (fresh / "data/CONFIG.local.py").read_text()
    assert ("Spot files found" in capsys.readouterr().out) == (outcome == "yes")
    assert not wizard.fresh_example()


@pytest.mark.parametrize("existing", ["ud/spot2026_config.json", "ud/strategies/custom.py",
                                      "ud/data/candles", "data/backtest-settings.json",
                                      "data/CONFIG.local.py"])
def test_preserve_existing(fresh, monkeypatch, existing):
    """Do not modify existing workspaces or credentials."""
    paths = [fresh / p for p in (existing, ".env", "deployment/config/runtime.env")]
    for path in paths:
        path.write_text("unchanged")
    answers(monkeypatch, "n")
    wizard.main()
    assert all(path.read_text() == "unchanged" for path in paths)
    assert not (fresh / "ud/futures2026_config.json").exists()


def test_exclusive_create(fresh):
    """Never follow a dangling credential symlink."""
    path = fresh / ".env"
    path.symlink_to(fresh / "target")
    with pytest.raises(FileExistsError):
        wizard.create(path, b"", os.getuid(), os.getgid())
    assert not (fresh / "target").exists()


def test_invalid_profile_blocks_download(fresh, monkeypatch):
    """Stop before contacting the exchange or saving secrets on profile errors."""
    answers(monkeypatch, "", "", "", "y", "n")
    calls = []
    monkeypatch.setattr(wizard, "freqtrade", lambda *args: calls.append(args[0]))
    with pytest.raises(ValueError, match="spot profile"):
        wizard.main()
    assert calls == ["show-config"]
    assert not (fresh / ".env").exists()


def test_cancel_before_saving(fresh, monkeypatch):
    """An interrupted prompt must not publish the pending LAN or AI settings."""
    monkeypatch.setenv("WEB_HOST", "0.0.0.0")
    monkeypatch.setattr("builtins.input", lambda _: "2" if "provider" in _ else "model")

    def cancel(prompt):
        raise KeyboardInterrupt

    monkeypatch.setattr(wizard.getpass, "getpass", cancel)
    with pytest.raises(KeyboardInterrupt):
        wizard.main()
    assert not (fresh / ".env").exists()
    assert not (fresh / "deployment/config/runtime.env").exists()


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_save_alternate_web_port(fresh, monkeypatch, host):
    """Persist the chosen port and retain the intended listener scope."""
    monkeypatch.setenv("WEB_HOST", host)
    answers(monkeypatch, "", "", "n", "n")
    wizard.main("5001")
    path = fresh / "deployment/config/runtime.env"
    assert dotenv_values(path).get("WEB_HOST", "127.0.0.1") == host
    assert dotenv_values(path)["WEB_PORT"] == "5001"
    assert path.stat().st_mode & 0o777 == 0o640


def test_port_change_preserves_runtime_overrides(fresh, monkeypatch):
    """Retain the existing host, Redis and comments when replacing a busy port."""
    path = fresh / "deployment/config/runtime.env"
    path.write_text("# local\nWEB_PORT=5111\nWEB_HOST=127.0.0.1\nREDIS_PORT=17000")
    answers(monkeypatch, "", "", "n", "n")
    wizard.main("5001")
    assert path.read_text() == "# local\nWEB_HOST=127.0.0.1\nREDIS_PORT=17000\nWEB_PORT=5001\n"


@pytest.mark.parametrize("confirmation,expected", [("FULL LAN", "0.0.0.0 full"),
                                                  ("LAN", "127.0.0.1 read-only"),
                                                  ("", "127.0.0.1 read-only")])
def test_full_lan_explicit_consent(tmp_path, confirmation, expected):
    """Warn before enabling unauthenticated strategy execution."""
    installer = Path(__file__).resolve().parents[1] / "deployment/install.sh"
    result = subprocess.run(["bash", "-ec",
                             'source "$1"; INSTALL_DIR=$2; choose_access; echo "$WEB_HOST $WEB_LAN_ACCESS"',
                             "bash", str(installer), str(tmp_path)], input=f"3\n{confirmation}\n",
                            capture_output=True, text=True, check=True)
    assert "NEVER EXPOSE STRATSCORER TO THE INTERNET" in result.stdout
    assert "FULL ACCESS WITHOUT LOGIN" in result.stdout
    assert result.stdout.splitlines()[-1] == expected


def test_full_lan_persistence(fresh, monkeypatch):
    """Keep the explicit full mode with the selected service port."""
    monkeypatch.setenv("WEB_HOST", "0.0.0.0")
    monkeypatch.setenv("WEB_LAN_ACCESS", "full")
    answers(monkeypatch, "", "", "n", "n")
    wizard.main("5001")
    assert dotenv_values(fresh / "deployment/config/runtime.env") == {
        "WEB_HOST": "0.0.0.0", "WEB_PORT": "5001", "WEB_LAN_ACCESS": "full"}


def test_resume_failed_validation(fresh, monkeypatch):
    """Retry validation and download without replacing the original example."""
    answers(monkeypatch, "", "", "", "y", "n")
    monkeypatch.setattr(wizard, "freqtrade", lambda *args: False)
    with pytest.raises(ValueError, match="spot profile"):
        wizard.main()
    paths = [fresh / p for p in ("data/CONFIG.local.py", "ud/spot2026_config.json",
                                 "ud/futures2026_config.json",
                                 "ud/strategies/stratscorertested/SampleStrategy.py")]
    before = [(p.stat().st_ino, p.read_bytes()) for p in paths]
    assert wizard.pending_example()
    calls = []
    answers(monkeypatch, "", "", "y", "y", "n")
    monkeypatch.setattr(wizard, "freqtrade", lambda *args: calls.append(args[0]) is None)
    wizard.main()
    assert calls == ["show-config", "show-config", "download-data"]
    assert before == [(p.stat().st_ino, p.read_bytes()) for p in paths]
    (fresh / "ud/data/prior.feather").touch()
    assert not wizard.pending_example()


@pytest.mark.parametrize("blocked", [True, False])
def test_service_interpreter_check(fresh, blocked):
    """Reject an inaccessible interpreter even with an executable launcher."""
    folder = fresh / "ft/.venv/bin"
    (folder / "python").symlink_to("/usr/bin/true")
    (folder / "freqtrade").chmod(0o755)
    runner = fresh / "runuser"
    runner.write_text('#!/bin/bash\n[[ "$1 $2 $3" == "-u stratscorer --" ]] || exit 3\n'
                      'echo "$*" >> "$LOG"\n'
                      'if [[ "$6" == */python && "$BLOCK" == yes ]]; then exit 1; fi\n')
    runner.chmod(0o755)
    script = Path(wizard.__file__).with_name("install.sh")
    result = subprocess.run(["bash", "-ec", 'source "$1"; FREQTRADE_DIR=$2; check_freqtrade_runtime',
                             "bash", script, fresh / "ft"], capture_output=True, text=True,
                            env=dict(os.environ, PATH=f"{fresh}:{os.environ['PATH']}",
                                     LOG=str(fresh / "calls"), BLOCK="yes" if blocked else "no"))
    assert result.returncode == int(blocked)
    assert ("--version" in (fresh / "calls").read_text()) != blocked
    assert ("namei -l" in result.stdout + result.stderr) == blocked


def test_configuration_import_permission_failure(fresh):
    """A working launcher can hide an unreadable dependency until show-config."""
    bin_dir = fresh / "ft/.venv/bin"
    launcher = bin_dir / "freqtrade"
    launcher.write_text('#!/bin/sh\ntest "$1" = --version\n')
    runner = fresh / "runuser"
    runner.write_text('#!/bin/sh\ntest "$2" = stratscorer || exit 3\nshift 3\nexec "$@"\n')
    python = bin_dir / "python"
    python.write_text('#!/bin/sh\nexec python3 -IB -c "import sys; sys.path.insert(0, sys.argv[1]); $3" "$FIXTURE"\n')
    for exe in (launcher, runner, python):
        exe.chmod(0o755)
    package = fresh / "freqtrade"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "configuration.py").write_text(
        'raise PermissionError(13, "private diagnostic", "typing_extensions.py")\n')
    script = Path(wizard.__file__).with_name("install.sh")
    result = subprocess.run(["bash", "-ec", 'source "$1"; FREQTRADE_DIR=$2; check_freqtrade_runtime',
                             "bash", script, fresh / "ft"], capture_output=True, text=True,
                            env=dict(os.environ, PATH=f"{fresh}:{os.environ['PATH']}", FIXTURE=str(fresh)))
    assert result.returncode == 1
    assert "typing_extensions.py" in result.stderr
    assert "private diagnostic" not in result.stderr
    assert "README step 2" in result.stdout + result.stderr


@pytest.mark.parametrize("reply,code", [("", 0), ("y", 0), ("y", 1), ("y", None)])
def test_optional_benchmark_without_sample(fresh, monkeypatch, capsys, reply, code):
    """Separate consent, service account, offline fallback and no implicit trading data."""
    answers(monkeypatch, "", "", "n", reply)
    calls = []

    def simulate(command, **kwargs):
        calls.append(command)
        if code is None:
            raise subprocess.TimeoutExpired(command, 1800)
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(wizard.subprocess, "run", simulate)
    wizard.main()
    assert calls == ([["runuser", "-u", "stratscorer", "--", str(fresh / ".venv/bin/python"),
                       "-IBu", str(fresh / "deployment/download_btc_benchmark.py"), "--latest"]]
                     if reply else [])
    out = capsys.readouterr().out
    assert ("Retry in Admin" in out) == (code != 0)
    assert "After startup" in out


def test_existing_benchmark_is_preserved(fresh, monkeypatch):
    """An existing download is never replaced by the first-use wizard."""
    path = fresh / "data/BTC_USDT-1d.feather"
    path.write_bytes(b"existing")
    answers(monkeypatch, "", "", "n")
    wizard.main()
    assert path.read_bytes() == b"existing"
