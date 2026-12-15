"""Private Discord configuration and delivery for reports and test messages."""

import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import requests

import CONFIG
from score_presentation import build_score_presentation


_WEBHOOK = re.compile(r"https://discord\.com/api/(?:v10/)?webhooks/[0-9]{1,20}/[A-Za-z0-9._-]{16,256}")


def _path():
    return Path(CONFIG.db_dir) / "discord.json"


def _settings():
    """An explicit removal also suppresses the environment fallback."""
    try:
        values = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        values = {"enabled": os.getenv("DISCORD_ENABLED", "").lower() in {"1", "true", "yes"},
                  "webhook": None}
    if (not isinstance(values, dict) or set(values) != {"enabled", "webhook"}
            or type(values["enabled"]) is not bool
            or not isinstance(values["webhook"], (str, type(None)))):
        raise ValueError("Invalid stored Discord settings")
    return values


def _url(values):
    url = values["webhook"]
    if url is None:
        url = CONFIG.discord_webhook_url
    return url if isinstance(url, str) and _WEBHOOK.fullmatch(url) else ""


def status():
    """Return only public state. Never return any part of the webhook token."""
    values = _settings()
    configured = bool(_url(values))
    return {"enabled": configured and values["enabled"], "configured": configured,
            "source": "Environment" if values["webhook"] is None else "Admin"}


def save(values):
    """Write a private override atomically. An empty field preserves the credential."""
    if values is None:
        settings = {"enabled": False, "webhook": ""}
    else:
        if (not isinstance(values, dict) or set(values) - {"enabled", "webhook"}
                or type(values.get("enabled")) is not bool or not isinstance(values.get("webhook", ""), str)):
            raise ValueError("Invalid settings")
        url = values.get("webhook", "").strip()
        if url and not _WEBHOOK.fullmatch(url):
            raise ValueError("Invalid Discord webhook")
        settings = {"enabled": values["enabled"], "webhook": url or _settings()["webhook"]}
        if settings["enabled"] and not _url(settings):
            raise ValueError("Missing webhook")
    path = _path()
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False, encoding="utf-8") as handle:
        temp = Path(handle.name)
        try:
            json.dump(settings, handle)
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def send_to_discord(message, thread_name="StratScorer"):
    """Use only the configured destination. Avoid logging webhook-bearing errors."""
    values = _settings()
    webhook = _url(values)
    if not values["enabled"] or not webhook:
        return False
    payload = {"content": message, "allowed_mentions": {"parse": []}}
    try:
        for forum in (False, True):
            if forum:
                payload["thread_name"] = thread_name[:100]
            response = requests.post(webhook, json=payload, timeout=10, allow_redirects=False)
            if response.status_code != 400:
                return response.status_code in (200, 204)
    except requests.RequestException:
        return False
    return False


def format_backtest_result_for_discord(result_data: dict) -> str:
    """
    Format backtest result data into a Discord-friendly message with markdown.
    
    Args:
        result_data (dict): Dictionary containing backtest results
    
    Returns:
        str: Formatted message for Discord
    """
    strategy = result_data.get('strategy_name', 'Unknown')
    timeframe = result_data.get('timeframe', 'Unknown')
    
    # Build the message
    lines = [
        "**StratScorer backtest result**",
        f"**`{strategy}`** | Timeframe: `{timeframe}`",
        "",
        "**📊 Key Performance Metrics**",
        "```"
    ]
    
    # Add key metrics
    # Note: winrate and max_drawdown_account are stored as decimals (0-1), need to multiply by 100
    winrate = result_data.get('winrate', 'N/A')
    if winrate != 'N/A' and winrate is not None:
        winrate = winrate * 100
    
    max_dd = result_data.get('max_drawdown_account', 'N/A')
    if max_dd != 'N/A' and max_dd is not None:
        max_dd = max_dd * 100
    
    score_presentation = build_score_presentation(result_data)
    metrics = [
        ('Total Profit', result_data.get('profit_total_pct', 'N/A'), '%'),
        ('Total Trades', result_data.get('total_trades', 'N/A'), ''),
        ('Win Rate', winrate, '%'),
        ('Profit Factor', result_data.get('profit_factor', 'N/A'), ''),
        ('Sharpe Ratio', result_data.get('sharpe', 'N/A'), ''),
        ('Max Drawdown', max_dd, '%'),
        ('Expectancy', result_data.get('expectancy', 'N/A'), ''),
        ('Research Score', score_presentation['export_text'], ''),
    ]
    
    for label, value, unit in metrics:
        if value != 'N/A' and value is not None:
            if isinstance(value, (int, float)):
                if unit == '%':
                    lines.append(f"{label:20s}: {value:>10.2f}{unit}")
                else:
                    lines.append(f"{label:20s}: {value:>10.2f}")
            else:
                lines.append(f"{label:20s}: {value:>10}{unit}")
        else:
            lines.append(f"{label:20s}: {value:>10}")
    
    lines.append("```")
    
    # Add timestamp
    timestamp = result_data.get('timestamp', '')
    if timestamp:
        lines.append(f"*Backtest completed: {timestamp}*")
    
    return "\n".join(lines)
