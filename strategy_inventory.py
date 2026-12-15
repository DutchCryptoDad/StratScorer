"""Persistent, process-safe previews of locally available strategy files."""

from __future__ import annotations

import ast
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Callable, Iterator

import CONFIG


CACHE_VERSION = 2
_PROCESS_LOCK = threading.RLock()


def discover_strategy_class(file_path: Path) -> str | None:
    """Return one direct ``IStrategy`` subclass without importing user code."""
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return None

    names = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {
            base.id if isinstance(base, ast.Name) else base.attr
            for base in node.bases
            if isinstance(base, (ast.Name, ast.Attribute))
        }
        if "IStrategy" in bases:
            names.append(node.name)
    return names[0] if len(names) == 1 else None


@contextmanager
def _exclusive_file_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class StrategyInventory:
    """Cache strategy preview metadata across requests, workers, and restarts."""

    def __init__(
        self,
        strategies_dir: str | Path,
        cache_path: str | Path,
        parser: Callable[[Path], str | None] = discover_strategy_class,
    ) -> None:
        self.strategies_dir = Path(strategies_dir).resolve()
        self.cache_path = Path(cache_path).resolve()
        self.lock_path = self.cache_path.with_suffix(f"{self.cache_path.suffix}.lock")
        self.parser = parser

    def list(self) -> list[dict[str, object]]:
        """Return sorted inventory rows, parsing only new or modified files."""
        with _PROCESS_LOCK, _exclusive_file_lock(self.lock_path):
            files = self._strategy_files()
            signatures = {}
            existing_files = []
            for file in files:
                try:
                    stat = file.stat()
                except FileNotFoundError:
                    continue
                signatures[file.name] = {
                    "mtime_ns": stat.st_mtime_ns,
                    "size": stat.st_size,
                }
                existing_files.append(file)

            cached = self._load_cache()
            entries = cached.get("entries", {})
            changed = False
            current_names = set(signatures)

            for stale_name in set(entries) - current_names:
                del entries[stale_name]
                changed = True

            by_name = {file.name: file for file in existing_files}
            for filename, signature in signatures.items():
                entry = entries.get(filename)
                if (
                    not isinstance(entry, dict)
                    or not {"filename", "name", "coverage_name", "path"}.issubset(entry)
                    or entry.get("mtime_ns") != signature["mtime_ns"]
                    or entry.get("size") != signature["size"]
                ):
                    file = by_name[filename]
                    class_name = self.parser(file)
                    entries[filename] = {
                        **signature,
                        "filename": filename,
                        "path": filename,
                        "class_name": class_name,
                        "name": class_name or filename,
                        "coverage_name": class_name or file.stem,
                    }
                    changed = True

            if changed or cached.get("root") != str(self.strategies_dir):
                self._write_cache(entries)

            class_files: dict[str, list[str]] = {}
            for entry in entries.values():
                class_name = entry.get("class_name")
                if class_name:
                    class_files.setdefault(str(class_name), []).append(
                        str(entry["filename"])
                    )
            for entry in entries.values():
                class_name = entry.get("class_name")
                conflicts = sorted(class_files.get(str(class_name), []), key=str.lower)
                if not class_name:
                    entry.update({
                        "selectable": False,
                        "availability_status": "unparseable",
                        "availability_reason": (
                            "Cannot backtest: the file does not contain exactly one "
                            "direct IStrategy subclass."
                        ),
                        "conflicting_files": [],
                    })
                elif len(conflicts) > 1:
                    entry.update({
                        "selectable": False,
                        "availability_status": "ambiguous_class",
                        "availability_reason": (
                            f"Cannot backtest: class {class_name} is defined by "
                            + ", ".join(conflicts)
                        ),
                        "conflicting_files": conflicts,
                    })
                else:
                    entry.update({
                        "selectable": True,
                        "availability_status": "available",
                        "availability_reason": None,
                        "conflicting_files": [],
                    })

            return sorted(
                (dict(entry) for entry in entries.values()),
                key=lambda item: str(item["name"]).lower(),
            )

    def _strategy_files(self) -> list[Path]:
        if not self.strategies_dir.exists():
            return []
        return sorted(
            (
                file
                for file in self.strategies_dir.glob("*.py")
                if not file.name.startswith("_") and file.is_file()
            ),
            key=lambda file: file.name.lower(),
        )

    def _load_cache(self) -> dict[str, object]:
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return {"version": CACHE_VERSION, "root": str(self.strategies_dir), "entries": {}}
        if (
            payload.get("version") != CACHE_VERSION
            or payload.get("root") != str(self.strategies_dir)
            or not isinstance(payload.get("entries"), dict)
        ):
            return {"version": CACHE_VERSION, "root": str(self.strategies_dir), "entries": {}}
        return payload

    def _write_cache(self, entries: dict[str, object]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": CACHE_VERSION,
            "root": str(self.strategies_dir),
            "entries": entries,
        }
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{self.cache_path.name}.",
            suffix=".tmp",
            dir=self.cache_path.parent,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary_name, 0o600)
            os.replace(temporary_name, self.cache_path)
        finally:
            try:
                Path(temporary_name).unlink()
            except FileNotFoundError:
                pass


def get_strategy_inventory() -> list[dict[str, object]]:
    """Return the configured strategy inventory from its durable runtime cache."""
    cache_path = Path(CONFIG.db_dir) / "strategy_inventory.json"
    return StrategyInventory(CONFIG.strategies_dir, cache_path).list()


def find_strategy_inventory(identifier: str) -> dict[str, object] | None:
    """Return one cached preview matching a class name, filename, or path."""
    candidate = str(identifier or "").strip()
    if not candidate:
        return None
    basename = Path(candidate).name
    rows = get_strategy_inventory()

    for row in rows:
        if basename in {row.get("filename"), row.get("path")}:
            return row

    matches = [
        row for row in rows
        if candidate in {row.get("name"), row.get("class_name"), row.get("coverage_name")}
    ]
    return matches[0] if matches else None
