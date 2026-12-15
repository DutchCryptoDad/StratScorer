"""Rebuild the pinned BTC/USDT daily benchmark locally from Binance Spot archives."""

import argparse
import csv
import fcntl
import os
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
    for attempt in range(3):
        try:
            response = session.get(URL + name, timeout=(10, 30))
            response.raise_for_status()
            return response.content
        except requests.RequestException:
            if attempt == 2:
                raise
            sleep(2 ** attempt)


def candles(name, digest, payload):
    """Verify the ZIP before reading its CSV in memory, without extracting files."""
    if sha256(payload).hexdigest() != digest:
        raise ValueError(f"Checksum mismatch for {name}. Review upstream revisions.")
    with ZipFile(BytesIO(payload)) as archive:
        with archive.open(name.removesuffix(".zip") + ".csv") as stream:
            for row in csv.reader(TextIOWrapper(stream, encoding="ascii")):
                stamp = int(row[0])
                # Binance switched spot timestamps to microseconds in January 2025.
                scale = 1_000_000 if stamp >= 10**15 else 1_000
                instant = datetime.fromtimestamp(stamp // scale, timezone.utc)
                if stamp % (86400 * scale):
                    raise ValueError(f"Non-midnight timestamp in {name}")
                if instant.date() > END:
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
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp) / "benchmark.feather"
        frame.to_feather(path)
        if not pd.read_feather(path).equals(frame):
            raise ValueError("Feather verification failed")
        output.hardlink_to(path)
    return f"{len(rows)} UTC days, {START} to {END}. SHA256 {sha256(output.read_bytes()).hexdigest()}"


def publish(output, fetch, *, update=False, rollback=False, progress=None):
    """Serialize maintenance with the web installer and keep a verified rollback point."""
    lock = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if output.is_symlink():
            raise ValueError("Refusing a symbolic link")
        if not rollback and (not update or not output.exists()):
            return build(output, fetch, progress)
        previous = output.with_name(output.name + ".previous")
        checksum = previous.with_suffix(".previous.sha256")
        if rollback:
            if previous.is_symlink() or sha256(previous.read_bytes()).hexdigest() != checksum.read_text():
                raise ValueError("Rollback checksum mismatch")
            previous.replace(output)
            checksum.unlink()
            return "Restored previous BTC benchmark"
        with tempfile.TemporaryDirectory(dir=output.parent) as temp:
            candidate = Path(temp) / "candidate"
            summary = build(candidate, fetch, progress)
            original = sha256(output.read_bytes()).hexdigest()
            if original == sha256(candidate.read_bytes()).hexdigest():
                return "Already installed. " + summary
            backup = Path(temp) / "backup"
            backup.hardlink_to(output)
            digest = Path(temp) / "digest"
            digest.write_text(original)
            backup.replace(previous)
            digest.replace(checksum)
            candidate.replace(output)
            return summary
    finally:
        os.close(lock)


def main():
    """Download only on explicit operator request."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT.parent / "data" / "BTC_USDT-1d.feather")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    with requests.Session() as session:
        try:
            print(publish(args.output, lambda name: download(session, name), update=args.update,
                          rollback=args.rollback, progress=print))
        except (ValueError, KeyError, OSError, BadZipFile) as exc:
            parser.exit(1, f"Benchmark download failed. {exc}\n")


if __name__ == "__main__":
    main()
