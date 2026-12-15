# Contributing

Send focused changes with a reproduction, automated tests, any data migration
or rollback notes and screenshots for UI changes. Submit only material you can
license under AGPL-3.0-only. Follow [security reporting](SECURITY.md) for
sensitive issues. Keep credentials and internal datasets out of commits.

## Clean checkout

Use a disposable Linux x86-64 environment with CPython 3.12, Redis binaries,
SQLite CLI, OpenSSL and Node.js. Do not use a production host or live paths.
The dependency locks were exercised on Debian 13 with CPython 3.12.16.
CI targets Ubuntu 24.04. A live Freqtrade installation is optional for tests.

```bash
python3.12 -m venv .venv
python3.12 -m venv .venv-mcp
.venv/bin/python -m pip install --require-hashes -r requirements-test.txt
.venv-mcp/bin/python -m pip install --require-hashes -r requirements-mcp.txt
export STRATSCORER_DB_DIR="$(mktemp -d)" REDIS_PORT=16382 MCP_WEB=0
export MCP_PYTHON="$PWD/.venv-mcp/bin/python"
.venv/bin/python -m migrations.run_migrations
.venv/bin/python -m migrations.run_migrations --check
.venv/bin/python -m pytest -q -rs tests/
```

Check skips as well as failures. The tests use synthetic fixtures. For service
testing isolate every writable path and use a dedicated Redis instance.

## Dependency and release policy

Deploy from the source checkout. The web dependency inputs and test extra
live in `pyproject.toml`. The separately installed SDK has its own input
`requirements-mcp.in`. Install from the generated, hashed locks. The test
lock includes the exact web set plus test tools. A runtime install uses
`requirements.txt` alone for the web environment.

To deliberately refresh the locks, use uv 0.13.15 in an isolated development
environment with Python 3.12. Review every resolved change and license.

```bash
flags=(--no-header --no-annotate --python 3.12 --upgrade --generate-hashes --only-binary=:all:)
uv pip compile "${flags[@]}" pyproject.toml -o requirements.txt
uv pip compile "${flags[@]}" --extra test -c requirements.txt pyproject.toml -o requirements-test.txt
uv pip compile "${flags[@]}" requirements-mcp.in -o requirements-mcp.txt
```

[Source checks](.github/workflows/check.yml) verify installed package versions
and license declarations, first-party and chart notices, current Python and
npm advisories, secret scanning, migrations and the full test suite. No
advisory exemptions are configured. Registry access failures block this gate.
A declaration check does not audit bundled native code. Review upstream
licenses and all binary dependencies before distributing anything beyond
the source checkout. The release includes the verified ECharts bundle and
notices, separate from Python package downloads.

Matplotlib supplies report graphics. Plotly, Kaleido and Schedule are unused
by the shipped workflows. The active AI providers use their native clients.
Retired model-generated robustness interpretations and the empty Python
backtest stub are unsupported. Use deterministic validation and the
interactive `python main.py --dry-run` preview with trusted local inputs.
The [optional authenticated MCP command](docs/19_MCP_SERVER.md#optional-authenticated-lan-mode)
remains available separately from the default read-only connection.
