#!/usr/bin/env python3
"""Create and verify StratScorer backup reconciliation manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


FORMAT_VERSION = 1
ARTIFACT_FIELDS = {
    "json_file_path": "trade_data_jsons",
    "strategy_file_path": "strategy_and_config_files",
    "config_file_path": "strategy_and_config_files",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive_member(path: Path) -> str:
    return str(path.resolve()).lstrip("/")


def table_exists(connection: sqlite3.Connection, table: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def database_checks(connection: sqlite3.Connection) -> tuple[str, list[list[Any]]]:
    integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
    integrity = "\n".join(str(row[0]) for row in integrity_rows)
    foreign_keys = [list(row) for row in connection.execute("PRAGMA foreign_key_check")]
    return integrity, foreign_keys


def table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    for (name,) in tables:
        quoted = '"' + str(name).replace('"', '""') + '"'
        counts[str(name)] = int(connection.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
    return dict(sorted(counts.items()))


def resolve_artifact(
    stored_path: str,
    field: str,
    install_dir: Path,
) -> Path | None:
    expected_root = (install_dir / ARTIFACT_FIELDS[field]).resolve()
    supplied = Path(stored_path)
    candidates = [supplied, expected_root / supplied.name]
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(expected_root)
        except (FileNotFoundError, OSError, ValueError):
            continue
        if resolved.is_file():
            return resolved
    return None


def validate_json_file(path: Path) -> str | None:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        if not isinstance(value, dict):
            return "top-level JSON value is not an object"
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return str(exc)
    return None


def create_manifest(args: argparse.Namespace) -> int:
    database = Path(args.database).resolve(strict=True)
    install_dir = Path(args.install_dir).resolve(strict=True)
    user_data_dir = Path(args.user_data_dir).resolve(strict=True)
    output = Path(args.output)

    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        integrity, foreign_key_violations = database_checks(connection)
        counts = table_counts(connection)
        artifacts: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        invalid_json: list[dict[str, Any]] = []
        hash_cache: dict[Path, tuple[str, int]] = {}

        if table_exists(connection, "backtests"):
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(backtests)").fetchall()
            }
            required = {"id", *ARTIFACT_FIELDS}
            absent_columns = sorted(required - columns)
            if absent_columns:
                missing.append(
                    {"reason": "missing_backtests_columns", "columns": absent_columns}
                )
            else:
                query = "SELECT id, json_file_path, strategy_file_path, config_file_path FROM backtests ORDER BY id"
                for row in connection.execute(query):
                    row_id = int(row[0])
                    values = dict(zip(ARTIFACT_FIELDS, row[1:]))
                    if not values["json_file_path"]:
                        missing.append(
                            {
                                "backtest_id": row_id,
                                "field": "json_file_path",
                                "stored_path": None,
                                "reason": "required_reference_is_empty",
                            }
                        )
                    for field, value in values.items():
                        if not value:
                            continue
                        resolved = resolve_artifact(str(value), field, install_dir)
                        if resolved is None:
                            missing.append(
                                {
                                    "backtest_id": row_id,
                                    "field": field,
                                    "stored_path": str(value),
                                    "reason": "artifact_not_found_under_approved_root",
                                }
                            )
                            continue
                        if resolved not in hash_cache:
                            hash_cache[resolved] = (sha256_file(resolved), resolved.stat().st_size)
                            if field == "json_file_path":
                                json_error = validate_json_file(resolved)
                                if json_error:
                                    invalid_json.append(
                                        {
                                            "backtest_id": row_id,
                                            "path": str(resolved),
                                            "reason": json_error,
                                        }
                                    )
                        digest, size = hash_cache[resolved]
                        artifacts.append(
                            {
                                "backtest_id": row_id,
                                "field": field,
                                "stored_path": str(value),
                                "resolved_path": str(resolved),
                                "archive_member": archive_member(resolved),
                                "sha256": digest,
                                "size": size,
                            }
                        )
        else:
            missing.append({"reason": "backtests_table_missing"})

        status = (
            "PASS"
            if integrity == "ok" and not foreign_key_violations and not missing and not invalid_json
            else "FAIL"
        )
        manifest = {
            "format": "stratscorer-backup-manifest",
            "format_version": FORMAT_VERSION,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "status": status,
            "source": {
                "install_dir": str(install_dir),
                "user_data_dir": str(user_data_dir),
            },
            "database": {
                "filename": database.name,
                "size": database.stat().st_size,
                "sha256": sha256_file(database),
                "integrity_check": integrity,
                "foreign_key_violations": foreign_key_violations,
                "table_counts": counts,
            },
            "artifact_reconciliation": {
                "status": "PASS" if not missing and not invalid_json else "FAIL",
                "references": len(artifacts),
                "unique_files": len(hash_cache),
                "missing": missing,
                "invalid_json": invalid_json,
                "artifacts": artifacts,
            },
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.partial")
        temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(output)

        print(f"Manifest status: {status}")
        print(f"Database tables: {len(counts)}")
        print(f"Backtest rows: {counts.get('backtests', 0)}")
        print(f"Artifact references: {len(artifacts)}")
        print(f"Unique artifact files: {len(hash_cache)}")
        print(f"Missing artifacts: {len(missing)}")
        print(f"Invalid result JSON files: {len(invalid_json)}")
        print(f"Foreign-key violations: {len(foreign_key_violations)}")
        return 0 if status == "PASS" else 1
    finally:
        connection.close()


def load_manifest(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("format") != "stratscorer-backup-manifest":
        raise ValueError("unrecognized manifest format")
    if value.get("format_version") != FORMAT_VERSION:
        raise ValueError(f"unsupported manifest version: {value.get('format_version')}")
    return value


def verify_manifest(args: argparse.Namespace) -> int:
    database = Path(args.database).resolve(strict=True)
    manifest = load_manifest(Path(args.manifest))
    archive_members = {
        line.rstrip("\n") for line in Path(args.archive_list).read_text(encoding="utf-8").splitlines()
    }
    errors: list[str] = []

    expected_hash = manifest["database"]["sha256"]
    if sha256_file(database) != expected_hash:
        errors.append("database SHA-256 differs from manifest")

    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        integrity, foreign_key_violations = database_checks(connection)
        counts = table_counts(connection)
    finally:
        connection.close()
    if integrity != "ok":
        errors.append(f"database integrity_check returned {integrity!r}")
    if foreign_key_violations:
        errors.append(f"database has {len(foreign_key_violations)} foreign-key violations")
    if counts != manifest["database"]["table_counts"]:
        errors.append("database table counts differ from manifest")

    reconciliation = manifest["artifact_reconciliation"]
    if manifest.get("status") != "PASS" or reconciliation.get("status") != "PASS":
        errors.append("manifest was not created with PASS status")
    for artifact in reconciliation.get("artifacts", []):
        if artifact["archive_member"] not in archive_members:
            errors.append(
                f"archive is missing backtest {artifact['backtest_id']} {artifact['field']}: "
                f"{artifact['archive_member']}"
            )
            if len(errors) >= 20:
                break

    print(f"Manifest format version: {manifest['format_version']}")
    print(f"Database integrity: {'PASS' if integrity == 'ok' else 'FAIL'}")
    print(f"Foreign-key check: {'PASS' if not foreign_key_violations else 'FAIL'}")
    print(f"Artifact references checked: {len(reconciliation.get('artifacts', []))}")
    print(f"Reconciliation: {'PASS' if not errors else 'FAIL'}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 0 if not errors else 1


def verify_restored_files(args: argparse.Namespace) -> int:
    manifest = load_manifest(Path(args.manifest))
    errors: list[str] = []
    checked: dict[Path, str] = {}
    for artifact in manifest["artifact_reconciliation"].get("artifacts", []):
        path = Path("/") / artifact["archive_member"]
        if not path.is_file():
            errors.append(f"restored artifact missing: {path}")
        else:
            actual = checked.setdefault(path, sha256_file(path))
            if actual != artifact["sha256"]:
                errors.append(f"restored artifact hash mismatch: {path}")
        if len(errors) >= 20:
            break
    print(f"Restored unique artifacts checked: {len(checked)}")
    print(f"Restored artifact reconciliation: {'PASS' if not errors else 'FAIL'}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 0 if not errors else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create")
    create.add_argument("--database", required=True)
    create.add_argument("--install-dir", required=True)
    create.add_argument("--user-data-dir", required=True)
    create.add_argument("--output", required=True)
    create.set_defaults(handler=create_manifest)

    verify = subparsers.add_parser("verify")
    verify.add_argument("--database", required=True)
    verify.add_argument("--manifest", required=True)
    verify.add_argument("--archive-list", required=True)
    verify.set_defaults(handler=verify_manifest)

    restored = subparsers.add_parser("verify-restored-files")
    restored.add_argument("--manifest", required=True)
    restored.set_defaults(handler=verify_restored_files)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return int(args.handler(args))
    except (OSError, sqlite3.Error, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"Manifest error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
