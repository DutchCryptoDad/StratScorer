"""Interactive first installation. Never import user configuration as root."""

import getpass
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tempfile
import warnings

ROOT = Path(__file__).resolve().parents[1]
USER_DATA = Path("/opt/user_data")
FREQTRADE = Path("/opt/freqtrade")
PROVIDERS = {"1": "disabled", "2": "openai", "3": "anthropic",
             "4": "openrouter", "5": "local", "6": "disabled"}


def confirm(prompt, default=False):
    """Ask for an explicit yes or no."""
    while True:
        answer = input(prompt + (" [Y/n] " if default else " [y/N] ")).strip().lower()
        if not answer:
            return default
        if answer in {"yes", "y", "no", "n"}:
            return answer.startswith("y")


def secret(prompt, pattern, optional=False):
    """Refuse visible input when the terminal cannot suppress echo."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        while True:
            value = getpass.getpass(prompt)
            if (optional and not value) or re.fullmatch(pattern, value):
                return value
            print("Invalid format. Try again or press Ctrl+C to cancel.")


def ai_settings(reconfigure=False):
    """Collect dotenv-safe settings without sending messages or contacting models."""
    print("AI analysis can send results to a provider and incur charges. Backtests need no AI.")
    print("1 Disabled (default)    2 ChatGPT (OpenAI API)    3 Claude (Anthropic API)")
    print("4 OpenRouter            5 Local (Ollama)          6 Other")
    while (choice := input("Choose AI provider [1]: ").strip() or "1") not in PROVIDERS:
        print("Enter a number from 1 to 6.")
    provider = PROVIDERS[choice]
    values = {"AI_PROVIDER": provider, "AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS": "false"}
    if choice == "6":
        print("AI remains disabled. See README.md step 6, Other providers.")
    if provider != "disabled":
        prefix = "OLLAMA" if provider == "local" else provider.upper()
        while not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,199}",
                               model := input("Exact model ID from your provider: ").strip()):
            print("Enter a model identifier without spaces.")
        values[prefix + "_MODEL"] = model
        if provider in ("openai", "anthropic"):
            values[prefix + "_SIMPLE_MODEL"] = model
        if provider == "openrouter":
            values["OPENROUTER_MODEL_CHOICES"] = model
        local = provider == "local"
        if local and not reconfigure:
            values["OLLAMA_BASE_URL"] = "http://127.0.0.1:11434"
            print("Using Ollama on this server at port 11434. See README step 6 for another host.")
        hint = ", blank keeps existing" if reconfigure else ", optional" if local else ""
        key = secret(f"API key (hidden{hint}): ",
                     r"[A-Za-z0-9._~+/=-]{1,1024}", optional=local or reconfigure)
        if key:
            values[prefix + "_API_KEY"] = key
    return values


def discord_url():
    """Validate a private channel webhook without displaying it."""
    return secret("Full Discord webhook URL (hidden): ",
                  r"https://discord\.com/api/(?:v10/)?webhooks/[0-9]{1,20}/[A-Za-z0-9._-]{16,256}")


def integrations():
    """Collect first-run provider and channel choices."""
    values = ai_settings()
    discord = ROOT / "data/discord.json"
    if os.path.lexists(discord):
        print("Keeping existing Discord settings.")
    elif confirm("Enable Discord delivery of reports to an authorized channel?"):
        values["DISCORD_WEBHOOK_URL"] = discord_url()
        values["DISCORD_ENABLED"] = "true"
    return "".join(f"{name}={value}\n" for name, value in values.items())


def create(path, content, owner, group):
    """Create a private file exclusively, including when a dangling link exists."""
    if path.parent.resolve() != path.parent:
        raise ValueError(f"Refusing linked directory for {path.name}")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fchown(fd, owner, group)
        os.fchmod(fd, 0o640)


def profile(market):
    """Build the credential-free BTC example."""
    pricing = {"price_side": "same", "use_order_book": True, "order_book_top": 1}
    pair = "BTC/USDT" if market == "spot" else "BTC/USDT:USDT"
    config = {
        "dry_run": True, "dry_run_wallet": 1000, "max_open_trades": 1,
        "stake_currency": "USDT", "stake_amount": 100, "tradable_balance_ratio": 0.99,
        "trading_mode": market, "timeframe": "1h",
        "exchange": {"name": "binance", "pair_whitelist": [pair], "pair_blacklist": []},
        "pairlists": [{"method": "StaticPairList"}],
        "entry_pricing": pricing, "exit_pricing": pricing,
    }
    if market == "futures":
        config["margin_mode"] = "isolated"
    return json.dumps(config, indent=2).encode()


def fresh_example():
    """Offer the preset only with an empty strategy and candle workspace."""
    return ((FREQTRADE / ".venv/bin/freqtrade").is_file()
            and (FREQTRADE / "freqtrade/templates/sample_strategy.py").is_file()
            and (USER_DATA / "strategies/stratscorertested").is_dir()
            and (USER_DATA / "data").is_dir()
            and all((USER_DATA / folder).resolve() == USER_DATA / folder
                    for folder in ("strategies", "data"))
            and not any(USER_DATA.glob("*.json"))
            and not any(os.path.lexists(ROOT / "data" / name)
                        for name in ("CONFIG.local.py", "backtest-settings.json"))
            and all(p.is_dir() and not p.is_symlink() for folder in ("strategies", "data")
                    for p in (USER_DATA / folder).rglob("*")))


def freqtrade(*args):
    """Run only the selected Freqtrade maintenance command as the service user."""
    try:
        result = subprocess.run(
            ["runuser", "-u", "stratscorer", "--", str(FREQTRADE / ".venv/bin/freqtrade"),
             *args, "--userdir", str(USER_DATA)], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def prepare_example(service, download):
    """Install the local Freqtrade template and short test settings."""
    strategy = USER_DATA / "strategies/stratscorertested/SampleStrategy.py"
    template = FREQTRADE / "freqtrade/templates/sample_strategy.py"
    if template.resolve() != template:
        raise ValueError("Refusing linked sample strategy")
    create(strategy, template.read_bytes(), service.pw_uid, service.pw_gid)
    for market in ("spot", "futures"):
        path = USER_DATA / f"{market}2026_config.json"
        create(path, profile(market), USER_DATA.stat().st_uid, service.pw_gid)
    install_dates(service)
    validate_example(download)


def validate_example(download):
    """Check both profiles as the service user before any network request."""
    for market in ("spot", "futures"):
        if not freqtrade("show-config", "-c", str(USER_DATA / f"{market}2026_config.json")):
            raise ValueError(f"Freqtrade could not validate the {market} profile. "
                             f"Run sudo -u stratscorer {FREQTRADE}/.venv/bin/freqtrade "
                             f"show-config -c {USER_DATA}/{market}2026_config.json "
                             f"--userdir {USER_DATA} >/dev/null")
    if download:
        print("Downloading spot candles as stratscorer (up to five minutes)...", flush=True)
        candles = USER_DATA / "data/binance"
        files = [candles / f"BTC_USDT-{tf}.feather" for tf in ("5m", "1h")]
        if freqtrade("download-data", "-c", str(USER_DATA / "spot2026_config.json"),
                     "--datadir", str(candles), "--timerange", "20231101-20240401",
                     "--timeframes", "5m", "1h", "--data-format-ohlcv", "feather") and all(
                         file.is_file() and file.stat().st_size for file in files):
            print("Spot files found. Verify dates in List Spot Data before running SampleStrategy.")
            return
        print("WARNING! Download incomplete. Check Binance availability and network access.")
    print("Before testing, use Admin > Freqtrade Maintenance > Download Spot Data (README step 5).")


SAMPLE_SETTINGS = (
    b'bt_tf = ["1h", "5m"]\nbt_tr = "20240101-20240401"\n'
    b'data_download_timerange = "20231101-20240401"\nuse_timeframe_detail = False\n'
)


def install_dates(service):
    """Apply the short test range without changing external profiles."""
    create(ROOT / "data/CONFIG.local.py", SAMPLE_SETTINGS, service.pw_uid, service.pw_gid)


def pending_example():
    """Recognize the original guided preset after an interrupted profile check."""
    def matches(path, expected):
        return (path.resolve() == path and path.is_file()
                and path.stat().st_size == len(expected) and path.read_bytes() == expected)

    return (not os.path.lexists(ROOT / "data/backtest-settings.json")
            and matches(ROOT / "data/CONFIG.local.py", SAMPLE_SETTINGS)
            and all(matches(USER_DATA / f"{market}2026_config.json", profile(market))
                    for market in ("spot", "futures"))
            and (USER_DATA / "strategies/stratscorertested/SampleStrategy.py").is_file()
            and not any(p.is_symlink() or not p.is_dir()
                        for p in (USER_DATA / "data").rglob("*")))


def save_listener(port, owner, group):
    """Persist the tested listener, retaining unrelated private runtime overrides."""
    if not re.fullmatch(r"[1-9][0-9]{3,4}", port) or not 1024 <= int(port) <= 65535:
        raise ValueError("Invalid web port")
    path = ROOT / "deployment/config/runtime.env"
    if not os.path.lexists(path):
        host = os.environ["WEB_HOST"]
        if host == "0.0.0.0" or port != "5000":
            lines = "WEB_HOST=0.0.0.0\n" if host == "0.0.0.0" else ""
            if host == "0.0.0.0" and os.getenv("WEB_LAN_ACCESS") == "full":
                lines += "WEB_LAN_ACCESS=full\n"
            if port != "5000":
                lines += f"WEB_PORT={port}\n"
            create(path, lines.encode(), owner, group)
        return
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Expected a regular runtime.env file")
    lines = path.read_text().splitlines(keepends=True)
    configured = [line.strip().split("=", 1)[1] for line in lines if line.startswith("WEB_PORT=")]
    if port == (configured[-1] if configured else "5000"):
        return
    remaining = "".join(line for line in lines if not line.startswith("WEB_PORT="))
    if remaining and not remaining.endswith("\n"):
        remaining += "\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write((remaining + f"WEB_PORT={port}\n").encode())
        handle.flush()
        os.fchown(handle.fileno(), owner, group)
        os.fchmod(handle.fileno(), 0o640)
    os.replace(handle.name, path)


def install_benchmark():
    """Fetch optional data with the service identity and allow offline setup."""
    try:
        result = subprocess.run(
            ["runuser", "-u", "stratscorer", "--", str(ROOT / ".venv/bin/python"),
             "-IBu", str(ROOT / "deployment/download_btc_benchmark.py"), "--latest"],
            timeout=1800, check=False,
        )
        if result.returncode == 0:
            print("BTC benchmark installed. Check coverage in Admin.")
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    print("WARNING: BTC benchmark download did not finish. Installation will continue. "
          "Retry in Admin > Freqtrade Maintenance > Download / Update BTC Benchmark.")


def main(port="5000"):
    """Collect all choices before writing any first-run settings."""
    service = pwd.getpwnam("stratscorer")
    owner = ROOT.stat().st_uid
    env = ROOT / ".env"
    if os.path.lexists(env):
        print("Keeping .env including AI and Discord settings.")
        settings = None
    else:
        settings = integrations()
    example = reuse = resume = False
    if fresh_example():
        example = confirm("Prepare SampleStrategy, BTC/USDT dry-run profiles and 5m/1h "
                          "for January through March 2024?", default=True)
    elif pending_example():
        resume = confirm("Resume the existing BTC/USDT example without replacing files?", default=True)
        if not resume:
            raise ValueError("Example setup paused. Existing files are unchanged.")
    elif (all((USER_DATA / f"{market}2026_config.json").is_file()
              for market in ("spot", "futures"))
          and not any(os.path.lexists(ROOT / "data" / name)
                      for name in ("CONFIG.local.py", "backtest-settings.json"))):
        reuse = confirm("Keep your Freqtrade profiles and use 5m/1h for January through March 2024? "
                        "Existing strategies and candles stay in place.")
    else:
        print("Skipping sample setup. Requires Freqtrade and fresh settings, strategies and data. "
              "See docs/01_INSTALLATION.md.")
    download = (example or resume) and confirm("Download 5m and 1h Binance spot candles including warm-up now? "
                                   "Review THIRD_PARTY.md first.")
    benchmark = not os.path.lexists(ROOT / "data/BTC_USDT-1d.feather") and confirm(
        "Download the daily Binance BTC/USDT benchmark for BTC comparisons and market regimes? "
        "Separate from trading candles. Review THIRD_PARTY.md first.")
    if example:
        prepare_example(service, download)
    if resume:
        validate_example(download)
    if reuse:
        install_dates(service)
        print("Check strategies and List Spot Data in Admin before running. See README step 5.")
    if settings:
        create(env, settings.encode(), owner, service.pw_gid)
    save_listener(port, owner, service.pw_gid)
    if benchmark:
        install_benchmark()
    print("After startup, open /run using your selected web access mode. See README.md steps 3–5.")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        sys.exit("Setup cancelled. Use an interactive terminal for hidden input.")
    except (OSError, ValueError) as error:
        sys.exit(f"Setup stopped. {error}")
