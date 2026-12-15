"""Regression tests for the durable strategy preview inventory."""

import json

from strategy_inventory import StrategyInventory, find_strategy_inventory


STRATEGY = "from freqtrade.strategy import IStrategy\nclass {name}(IStrategy):\n    pass\n"


def test_inventory_parses_unchanged_files_once_across_instances(tmp_path):
    strategies = tmp_path / "strategies"
    strategies.mkdir()
    cache = tmp_path / "runtime" / "inventory.json"
    (strategies / "Alpha.py").write_text(STRATEGY.format(name="Alpha"), encoding="utf-8")
    calls = []

    def parser(path):
        calls.append(path.name)
        return path.stem

    first = StrategyInventory(strategies, cache, parser=parser).list()
    second = StrategyInventory(strategies, cache, parser=parser).list()

    assert [row["name"] for row in first] == ["Alpha"]
    assert second == first
    assert calls == ["Alpha.py"]
    assert json.loads(cache.read_text(encoding="utf-8"))["version"] == 2


def test_inventory_disables_duplicate_classes_across_filenames(tmp_path):
    strategies = tmp_path / "strategies"
    strategies.mkdir()
    (strategies / "AliasOne.py").write_text(STRATEGY.format(name="Duplicate"), encoding="utf-8")
    (strategies / "AliasTwo.py").write_text(STRATEGY.format(name="Duplicate"), encoding="utf-8")

    rows = StrategyInventory(strategies, tmp_path / "inventory.json").list()

    assert len(rows) == 2
    assert all(row["selectable"] is False for row in rows)
    assert all(row["availability_status"] == "ambiguous_class" for row in rows)
    assert rows[0]["conflicting_files"] == ["AliasOne.py", "AliasTwo.py"]


def test_inventory_reconciles_modified_new_and_deleted_files(tmp_path):
    strategies = tmp_path / "strategies"
    strategies.mkdir()
    cache = tmp_path / "inventory.json"
    alpha = strategies / "Alpha.py"
    alpha.write_text(STRATEGY.format(name="Alpha"), encoding="utf-8")
    inventory = StrategyInventory(strategies, cache)
    assert [row["class_name"] for row in inventory.list()] == ["Alpha"]

    alpha.unlink()
    beta = strategies / "Beta.py"
    beta.write_text(STRATEGY.format(name="Beta"), encoding="utf-8")
    assert [row["class_name"] for row in inventory.list()] == ["Beta"]

    beta.write_text(STRATEGY.format(name="BetaChanged") + "# changed\n", encoding="utf-8")
    assert [row["class_name"] for row in inventory.list()] == ["BetaChanged"]


def test_inventory_ignores_private_and_non_python_files(tmp_path):
    (tmp_path / "_helper.py").write_text("raise RuntimeError", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("not a strategy", encoding="utf-8")
    assert StrategyInventory(tmp_path, tmp_path / "cache.json").list() == []


def test_find_inventory_accepts_class_filename_and_absolute_path(monkeypatch):
    rows = [{
        "filename": "Alias.py", "path": "Alias.py", "class_name": "ActualStrategy",
        "name": "ActualStrategy", "coverage_name": "ActualStrategy",
    }]
    monkeypatch.setattr("strategy_inventory.get_strategy_inventory", lambda: rows)

    assert find_strategy_inventory("ActualStrategy") == rows[0]
    assert find_strategy_inventory("Alias.py") == rows[0]
    assert find_strategy_inventory("/strategies/Alias.py") == rows[0]
    assert find_strategy_inventory("Missing") is None
