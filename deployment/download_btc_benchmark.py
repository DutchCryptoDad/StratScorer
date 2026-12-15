"""Install or extend the verified BTC/USDT daily benchmark locally from Binance Spot archives."""

import argparse
import csv
import fcntl
import os
import re
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import math
from pathlib import Path
import tempfile
from time import sleep
from zipfile import BadZipFile, ZipFile

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1] / "btc-data"
URL = "https://data.binance.vision/data/spot/monthly/klines/BTCUSDT/1d/"
DAILY_URL = URL.replace("/monthly/", "/daily/")
START = date(2017, 8, 17)
END = date(2026, 11, 30)
COLUMNS = ["date", "open", "high", "low", "close", "volume"]


def archives():
    """Only request the expected sequence of months from the pinned manifest."""
    lines = (ROOT / "binance-spot.sha256").read_text(encoding="ascii").splitlines()
    months = pd.period_range(START, END, freq="M")
    for line, month in zip(lines, months, strict=True):
        digest, name = line.split()
        if name != f"BTCUSDT-1d-{month}.zip" or len(bytes.fromhex(digest)) != 32:
            raise ValueError(f"Invalid manifest entry for {month}")
        yield name, digest


def download(session, name):
    """Retry temporary transport failures only a bounded number of times."""
    daily = re.fullmatch(r"BTCUSDT-1d-\d{4}-\d{2}-\d{2}\.zip(?:\.CHECKSUM)?", name)
    base = DAILY_URL if daily else URL
    limit = 512 if name.endswith(".CHECKSUM") else 256 * 1024
    for attempt in range(3):
        try:
            with session.get(base + name, timeout=(10, 30), stream=True) as response:
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_content(16384):
                    if len(payload) + len(chunk) > limit:
                        raise ValueError(f"Oversized response for {name}")
                    payload.extend(chunk)
                return bytes(payload)
        except requests.RequestException as exc:
            if attempt == 2 or (exc.response is not None and exc.response.status_code == 404):
                raise
            sleep(2 ** attempt)


def candles(name, digest, payload, *, day=None):
    """Verify the ZIP before reading its CSV in memory, without extracting files."""
    if sha256(payload).hexdigest() != digest:
        raise ValueError(f"Checksum mismatch for {name}. Review upstream revisions.")
    with ZipFile(BytesIO(payload)) as archive:
        members = archive.infolist()
        if len(members) != 1 or members[0].file_size > 512 * 1024:
            raise ValueError(f"Unexpected archive size or layout for {name}")
        with archive.open(name.removesuffix(".zip") + ".csv") as stream:
            for row in csv.reader(TextIOWrapper(stream, encoding="ascii")):
                if len(row) < 6:
                    raise ValueError(f"Invalid CSV row in {name}")
                stamp = int(row[0])
                # Binance switched spot timestamps to microseconds in January 2025.
                scale = 1_000_000 if stamp >= 10**15 else 1_000
                instant = datetime.fromtimestamp(stamp // scale, timezone.utc)
                if stamp % (86400 * scale):
                    raise ValueError(f"Non-midnight timestamp in {name}")
                if day is not None and instant.date() != day:
                    raise ValueError(f"Wrong daily timestamp for {name}")
                if day is None and instant.date() > END:
                    continue
                prices = list(map(float, row[1:6]))
                opening, high, low, close, volume = prices
                if (not all(map(math.isfinite, prices)) or volume < 0
                        or not 0 < low <= min(opening, close) <= max(opening, close) <= high):
                    raise ValueError(f"Invalid candle in {name}")
                yield instant, *prices


def build(output, fetch, progress=None):
    """Publish a complete file atomically and never replace an existing benchmark."""
    if output.exists():
        raise FileExistsError(f"Keeping existing file {output}. Choose a new --output path.")
    if END >= datetime.now(timezone.utc).date():
        raise ValueError("Benchmark includes an unfinished UTC candle")
    rows = []
    expected = START
    manifest = list(archives())
    for index, (name, digest) in enumerate(manifest, 1):
        if progress:
            progress(f"Downloading {name} ({index}/{len(manifest)})")
        for row in candles(name, digest, fetch(name)):
            if row[0].date() != expected:
                raise ValueError(f"Missing, duplicate or unordered day at {expected}")
            rows.append(row)
            expected += timedelta(days=1)
    if expected != END + timedelta(days=1):
        raise ValueError("Incomplete benchmark")
    frame = pd.DataFrame(rows, columns=COLUMNS)
    frame["date"] = frame["date"].astype("datetime64[ns, UTC]")
    return write_frame(frame, output)


def write_frame(frame, output):
    """Check the serialized data before exposing the new file."""
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp) / "benchmark.feather"
        frame.to_feather(path)
        if not pd.read_feather(path).equals(frame):
            raise ValueError("Feather verification failed")
        output.hardlink_to(path)
    return f"{len(frame)} UTC days through {frame.date.iloc[-1].date()}. SHA256 {sha256(output.read_bytes()).hexdigest()}"


def utc_today():
    """Use one UTC cutoff per operation."""
    return datetime.now(timezone.utc).date()


def extend(output, candidate, fetch, progress):
    """Append verified daily archives to a contiguous local series or a fresh pinned base."""
    today = utc_today()
    base = output if output.exists() else candidate.parent / "base"
    if not output.exists():
        build(base, fetch, progress)
    frame = pd.read_feather(base)
    if list(frame.columns) != COLUMNS or frame.empty:
        raise ValueError("Invalid benchmark columns")
    if len(frame) > (today - START).days:
        raise ValueError("Benchmark includes an unfinished UTC candle")
    expected = pd.date_range(START, periods=len(frame), tz="UTC")
    if not (frame.date == expected).all():
        raise ValueError("Invalid benchmark calendar")
    frame["date"] = frame["date"].astype("datetime64[ns, UTC]")
    for opening, high, low, close, volume in frame[COLUMNS[1:]].itertuples(index=False, name=None):
        if (not all(map(math.isfinite, (opening, high, low, close, volume))) or volume < 0
                or not 0 < low <= min(opening, close) <= max(opening, close) <= high):
            raise ValueError("Invalid installed candle")
    day = expected[-1].date() + timedelta(days=1)
    rows = []
    pending = ""
    while day < today:
        name = f"BTCUSDT-1d-{day}.zip"
        if progress:
            progress(f"Checking {day} UTC")
        try:
            digest, filename = fetch(name + ".CHECKSUM").decode("ascii").split()
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 404 or day != today - timedelta(days=1):
                raise
            pending = f" Binance has not published the checksum for {day} UTC yet."
            break
        if filename != name or len(bytes.fromhex(digest)) != 32:
            raise ValueError(f"Invalid checksum file for {day}")
        daily = list(candles(name, digest, fetch(name), day=day))
        if len(daily) != 1:
            raise ValueError(f"Expected exactly one candle for {day}")
        rows.extend(daily)
        day += timedelta(days=1)
    if not rows and output.exists():
        return f"No changes. Installed through {expected[-1].date()} UTC." + pending
    if rows:
        additions = pd.DataFrame(rows, columns=COLUMNS)
        additions["date"] = additions["date"].astype("datetime64[ns, UTC]")
        frame = pd.concat([frame, additions], ignore_index=True)
    return write_frame(frame, candidate) + pending


def acquire_lock(directory):
    """Share a nonblocking lock with the Admin background job."""
    lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(lock)
        raise
    return lock


def publish(output, fetch, *, update=False, rollback=False, progress=None, latest=False):
    """Serialize maintenance with the web installer and keep a verified rollback point."""
    lock = acquire_lock(output.parent)
    try:
        return publish_locked(output, fetch, update=update, rollback=rollback,
                              progress=progress, latest=latest)
    finally:
        os.close(lock)


def publish_locked(output, fetch, *, update, rollback=False, progress=None, latest=False):
    """Install a verified candidate while the caller owns the directory lock."""
    if output.is_symlink() or (output.exists() and not output.is_file()):
        raise ValueError("Expected a regular benchmark file")
    if not (rollback or latest or update):
        return build(output, fetch, progress)
    previous = output.with_name(output.name + ".previous")
    checksum = previous.with_suffix(".previous.sha256")
    if rollback:
        if (previous.is_symlink() or checksum.is_symlink()
                or sha256(previous.read_bytes()).hexdigest() != checksum.read_text()):
            raise ValueError("Rollback checksum mismatch")
        previous.replace(output)
        checksum.unlink()
        return "Restored previous BTC benchmark"
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        candidate = Path(temp) / "candidate"
        if output.exists() and not update:
            raise FileExistsError("Keeping existing benchmark")
        summary = extend(output, candidate, fetch, progress)
        if not candidate.exists():
            return summary
        if not output.exists():
            output.hardlink_to(candidate)
            return summary
        original = sha256(output.read_bytes()).hexdigest()
        backup = Path(temp) / "backup"
        backup.hardlink_to(output)
        digest = Path(temp) / "digest"
        digest.write_text(original)
        backup.replace(previous)
        digest.replace(checksum)
        candidate.replace(output)
        return summary


def main():
    """Download only on explicit operator request."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT.parent / "data" / "BTC_USDT-1d.feather")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--latest", action="store_true", help="Install through the latest closed day")
    mode.add_argument("--update", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    with requests.Session() as session:
        try:
            print(publish(args.output, lambda name: download(session, name), update=args.update,
                          rollback=args.rollback, latest=args.latest, progress=print))
        except (ValueError, KeyError, OSError, BadZipFile, OverflowError, TypeError) as exc:
            parser.exit(1, f"Benchmark download failed. {exc}\n")


if __name__ == "__main__":
    main()
