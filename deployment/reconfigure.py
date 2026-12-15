"""Plan changes privately and atomically replace only selected settings."""

import json
import os
from pathlib import Path
import pwd
import re
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deployment import setup_wizard as wizard
import web_settings

ROOT = wizard.ROOT
FILES = ("deployment/config/runtime.env", ".env", "data/discord.json",
         "data/CONFIG.local.py", "data/backtest-settings.json")


def read(path):
    """Refuse indirect files and retain the original bytes for recovery."""
    if path.resolve() != path or path.is_symlink():
        raise ValueError(f"Refusing linked settings path {path.name}")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"Expected a private regular file for {path.name}")
    return path.read_bytes()


def update_lines(content, values):
    """Keep unknown assignments and comments, refusing complex dotenv syntax."""
    lines = []
    for line in content.splitlines(keepends=True):
        if line.strip() and not line.lstrip().startswith("#"):
            match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*)", line.rstrip())
            if not match:
                raise ValueError("Edit nonstandard environment syntax manually.")
            raw = match[2]
            if raw.startswith(("'", '"')) and not re.fullmatch(
                    r"""('[^']*'|"[^"]*")\s*(#.*)?""", raw):
                raise ValueError("Edit multiline environment values manually.")
            if match[1] in values:
                continue
        lines.append(line)
    prefix = "".join(lines)
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    return prefix + "".join(f"{key}={value}\n" for key, value in values.items())


def choose(prompt, options):
    """Default to keeping the existing choice."""
    while True:
        reply = input(prompt + " [Enter keeps current]: ").strip()
        if not reply or reply in options:
            return reply


def settings():
    """Yield only requested edits. Do not execute local Python settings."""
    access = choose("Web access 1 local, 2 trusted LAN read-only, "
                    "3 trusted LAN full access without login", {"1", "2", "3"})
    if access == "3":
        print("=" * 64)
        print("DANGER! NEVER EXPOSE STRATSCORER TO THE INTERNET.")
        print("FULL ACCESS WITHOUT LOGIN on all IPv4 interfaces over plain HTTP.")
        print("Anyone who can reach this server can change settings, delete data,")
        print("upload Python strategies and run code as the service account.")
        print("Use only behind a firewall on a fully trusted private network.")
        print("No public proxy or router port forwarding. Firewall unchanged.")
        print("=" * 64)
        if input("Type FULL LAN to confirm, otherwise keep the current mode: ") != "FULL LAN":
            access = ""
    if access == "2":
        print("WARNING! All IPv4 interfaces, unencrypted HTTP. Reachable clients can read results "
              "and MCP without a password. Restrict your firewall first. Never expose to the internet.")
        if input("Type LAN to confirm: ") != "LAN":
            access = ""
    if access:
        yield 0, {"WEB_HOST": "127.0.0.1" if access == "1" else "0.0.0.0",
                  "WEB_LAN_ACCESS": "full" if access == "3" else "read-only"}
    if wizard.confirm("Change AI provider or model?"):
        values = wizard.ai_settings(reconfigure=True)
        values.pop("AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS")
        yield 1, values
    discord = choose("Discord 1 disable, 2 enable with a new webhook", {"1", "2"})
    if discord:
        url = wizard.discord_url() if discord == "2" else ""
        yield 2, json.dumps({"enabled": bool(url), "webhook": url})
    if wizard.confirm("Select existing Freqtrade profiles in /opt/user_data?"):
        changes = []
        for market in ("spot", "futures"):
            name = input(f"{market} profile filename (Enter keeps current): ").strip()
            if not name:
                continue
            path = wizard.USER_DATA / name
            if (not re.fullmatch(market + r"[A-Za-z0-9._-]*\.json", name)
                    or path.resolve() != path or not path.is_file()
                    or not wizard.freqtrade("show-config", "-c", str(path))):
                raise ValueError(f"Cannot validate {market} profile.")
            changes.append(f"{market}_cfg = {str(path)!r}\n")
        if changes:
            yield 3, "\n# Freqtrade profiles selected during maintenance\n" + "".join(changes)
    if wizard.confirm("Set backtest intervals, dates and detail mode?"):
        values = {"bt_tf": input("Timeframes separated by spaces (e.g. 5m 1h): ").split(),
                  "bt_tr": input("Range YYYYMMDD-YYYYMMDD: ").strip(),
                  "use_timeframe_detail": wizard.confirm("Use intra-candle detail?"),
                  "timeframe_detail": input("Detail timeframe [5m]: ").strip() or "5m"}
        yield 4, json.dumps(web_settings.validate(values))


def plan(folder):
    """Stage old and new content under a root-only temporary directory."""
    for index, value in settings():
        path = ROOT / FILES[index]
        old = read(path)
        text = (old or b"").decode()
        if index < 2:
            if index == 1 and value["AI_PROVIDER"] in {"openai", "anthropic", "openrouter"}:
                key = value["AI_PROVIDER"].upper() + "_API_KEY"
                if key not in value and not re.search(
                        rf"(?m)^\s*{key}\s*=[ \t]*[A-Za-z0-9._~+/=-]+[ \t]*$", text):
                    raise ValueError("Supply the provider key or configure it manually in .env.")
            value = update_lines(text, value)
        elif index == 3:
            value = text + value
        elif index == 4 and text:
            previous = web_settings.validate(json.loads(text))
            if "data_download_timerange" in previous:
                value = json.dumps({**json.loads(value), "data_download_timerange": previous["data_download_timerange"]})
        if old == value.encode():
            continue
        print("Pending change", FILES[index])
        if old is not None:
            (folder / f"{index}.old").write_bytes(old)
        (folder / f"{index}.new").write_bytes(value.encode())
        (folder / "ready").touch()


def publish(folder, restore=False):
    """Guard against intervening edits and restore only files we started changing."""
    service = pwd.getpwnam("stratscorer")
    for index, relative in enumerate(FILES):
        new = folder / f"{index}.new"
        marker = folder / f"{index}.started"
        if not new.exists() or (restore and not marker.exists()):
            continue
        path = ROOT / relative
        old = read(folder / f"{index}.old")
        current = read(path)
        if current != old and not (restore and current == new.read_bytes()):
            raise ValueError(f"Concurrent edit detected in {relative}.")
        if restore and old is None:
            path.unlink(missing_ok=True)
            continue
        owner = ROOT.stat().st_uid if index < 2 else service.pw_uid
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            handle.write(old if restore else new.read_bytes())
            handle.flush()
            os.fchown(handle.fileno(), owner, service.pw_gid)
            os.fchmod(handle.fileno(), 0o640 if index < 2 else 0o600)
        marker.touch()
        os.replace(handle.name, path)


if __name__ == "__main__":
    action, directory = sys.argv[1:]
    try:
        if action == "plan":
            plan(Path(directory))
        elif action in {"apply", "restore"}:
            publish(Path(directory), restore=action == "restore")
        else:
            sys.exit("Unknown maintenance action.")
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as error:
        sys.exit(f"Settings operation stopped ({type(error).__name__}). Check input and permissions.")
