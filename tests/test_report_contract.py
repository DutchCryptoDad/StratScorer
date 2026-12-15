from pathlib import Path

import pytest

import analysis_service
import validation


ROOT = Path(__file__).parents[1]


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def test_browser_fetches_server_chart_contract_without_hardcoded_wallet():
    javascript = read("static/report.js")
    assert "fetch(`/api/result/${id}/equity-curve`)" in javascript
    assert "processAndRender(data, chartData)" in javascript
    assert "renderEquityChart(chartData.equity_curve" in javascript
    assert "renderMonthlyChart(chartData.monthly_returns" in javascript
    assert "startingBalance = 1000" not in javascript
    assert "starting_balance || 1000" not in javascript
    assert "function calculateEquityCurve" not in javascript
    assert "function calculateDrawdown" not in javascript
    assert "function aggregateMonthlyStats" not in javascript


def test_word_charts_use_shared_portfolio_contract():
    exporter = read("report_export.py")
    assert "self.chart_data = build_chart_data(self.strategy_metrics)" in exporter
    assert "self.chart_data.get('equity_curve'" in exporter
    assert "self.chart_data.get('monthly_returns'" in exporter
    assert "start_balance = 1000" not in exporter


def test_ai_cache_key_changes_with_validation_contract(monkeypatch):
    backtest = {
        "strategy_name": "CacheFixture",
        "timeframe": "1h",
        "profit_total_pct": 10,
        "sharpe": 1.2,
        "total_trades": 100,
    }
    original = analysis_service.CostOptimizer.create_cache_key(backtest)
    monkeypatch.setattr(validation, "VALIDATION_METHOD_VERSION", "changed-method")
    changed = analysis_service.CostOptimizer.create_cache_key(backtest)
    assert changed != original


@pytest.mark.usefixtures("test_db")
def test_robustness_api_reports_unavailable_without_ai(client, tmp_path, monkeypatch):
    """The public route keeps canonical validation and refuses model interpretation."""
    import database
    import ai_providers
    monkeypatch.setattr(ai_providers, "invoke_narrative", lambda *a, **k: pytest.fail("AI requested"))
    path = tmp_path / "empty.json"
    path.write_text('{"strategy":{"TestStrategy":{"trades":[]}}}')
    db = database.get_db_connection()
    with db:
        db.execute("UPDATE backtests SET json_file_path = ? WHERE id = 1", (str(path),))
    db.close()
    url = "/api/analysis/backtest/1/robustness"
    data = client.get(url).get_json()["deterministic_validation"]
    validation.validate_result_contract(data)
    assert data["status"] == "unavailable"
    assert all(data[key]["pass"] is None for key in ("time_slicing", "monte_carlo", "rolling_underwater"))
    monkeypatch.setattr(validation, "run_all", lambda *a, **k: {})
    assert client.get(url).status_code == 422


def test_interactive_cli_dry_run(monkeypatch, capsys):
    """Keep strategy selection and dry-run preview without invoking the engine."""
    import main
    monkeypatch.setattr("builtins.input", lambda _: "Demo")
    monkeypatch.setattr(main, "analyze_strategy", lambda name: dict(
        strategy_name=name, can_short=False, trailing_stop=False, has_informative=False))
    monkeypatch.setattr(main.CONFIG, "bt_tf", ["1h", "4h"])
    monkeypatch.setattr(main.subprocess, "run", lambda *a, **k: pytest.fail("unexpected process"))
    main.run_backtest_interactive(dry_run=True)
    output = capsys.readouterr().out
    for tf in ["1h", "4h"]:
        assert f"--strategy Demo --timeframe {tf}" in output


def test_unavailable_validation_is_never_presented_as_a_failure():
    javascript = read("static/report.js")
    assert "validationData.status === 'complete'" in javascript
    assert "typeof validationData.overall_pass === 'boolean'" in javascript


def test_mixed_validation_result_reports_pass_count_not_fails_all():
    javascript = read("static/report.js")
    assert "component.pass === true" in javascript
    assert "Overall pass — ${passedTestCount} of ${totalTestCount} tests passed" in javascript
    assert "Overall fail — ${passedTestCount} of ${totalTestCount} tests passed" in javascript
    assert "Fails'} all tests" not in javascript


def test_validation_never_compounds_individual_trade_profit_ratio():
    validator = read("validation.py")
    assert validator.count("profit_ratio") == 1  # explanatory module docstring only
    assert "Trade-level ``profit_ratio``" in validator
    assert "item.return_ratio" in validator


def test_browser_renders_compact_monte_carlo_contract_without_legacy_arrays():
    javascript = read("static/report.js")
    assert "const percentiles = mc.equity_percentiles || {}" in javascript
    assert "const ddHistogram = mc.dd_histogram || {}" in javascript
    assert "const lsHistogram = mc.ls_histogram || {}" in javascript
    assert "mc.equity_paths" not in javascript
    assert "mc.dd_samples" not in javascript
    assert "mc.ls_samples" not in javascript
    assert "Array(maxStreak + 1)" not in javascript
    assert "Monte Carlo losing-streak distribution is unavailable." in javascript


def test_daily_trade_sum_and_wallet_return_in_word():
    """Compare actual Word cells with independent unequal-stake, zero and missing cases."""
    from report_export import StrategyReportExporter
    from docx import Document
    from io import BytesIO

    strategy = dict(starting_balance=1000, backtest_best_day=.15, backtest_worst_day=-.085,
                    daily_profit=[["2024-01-02", 20], ["2024-01-03", -51]])
    def rows():
        exporter = StrategyReportExporter(1, {"strategy": {"Test": strategy}}, {}, {"strategy_name": "Test"})
        exporter._add_best_worst_analysis_table()
        stream = BytesIO()
        exporter.doc.save(stream)
        stream.seek(0)
        return {r.cells[0].text: r.cells[1].text for r in Document(stream).tables[0].rows}

    values = rows()
    assert values["Best Day (sum of trade returns)"] == "15.00%"
    assert values["Worst Day (sum of trade returns)"] == "-8.50%"
    assert values["Best Day (realized portfolio)"] == "2.00%"
    assert values["Worst Day (realized portfolio)"] == "-5.00%"
    strategy.update(backtest_best_day=0, backtest_worst_day=None, daily_profit=[])
    values = rows()
    assert values["Best Day (sum of trade returns)"] == "0.00%"
    assert values["Worst Day (sum of trade returns)"] == "N/A"
    assert values["Best Day (realized portfolio)"] == "N/A"


def test_report_pair_and_daily_units_in_javascript():
    """Run the actual renderers with different stakes and separate daily denominators."""
    import shutil
    import subprocess
    import re
    if not shutil.which("node"):
        pytest.skip("Node is needed for report renderer checks")
    source = read("static/report.js")
    functions = ["stakeUnit", "stakeAmount", "stakeMoney", "renderGeneralMetrics", "renderPairsTable", "formatReturnRatio", "renderBestWorstAnalysis",
                 "formatDuration", "renderTextMetrics", "appendTableCell", "appendTextElement"]
    script = "\n".join(re.search(rf"^function {name}\(.*?^}}", source, re.M | re.S)[0]
                       for name in functions)
    subprocess.run(["node", "-e", script + """
const assert = require('node:assert/strict');
function element() {
    return {children: [], appendChild(x){this.children.push(x)}, replaceChildren(){this.children=[]}};
}
const nodes = {};
const window = {};
const document = {getElementById(id){return nodes[id] ??= element()},createElement:element};
renderPairsTable([
    {pair:'BTC/EUR',profit_abs:10,profit_ratio:.10,trade_duration:10},
    {pair:'BTC/EUR',profit_abs:-20,profit_ratio:-.05,trade_duration:20}
], 'EUR');
assert.equal(nodes.pairMean.textContent,'Avg Profit (EUR)');
assert.deepEqual(nodes.pairsBody.children[0].children.slice(3,6).map(c=>c.textContent),
                 ['-10.00','-5.00','2.50%']);
renderBestWorstAnalysis({backtest_best_day:.15,backtest_worst_day:-.085},
                        {best_day_ratio:.02,worst_day_ratio:-.05});
assert.deepEqual(nodes.bestWorstAnalysis.children.slice(4,8).map(c=>c.children[1].textContent),
                 ['15.00%','-8.50%','2.00%','-5.00%']);
assert.equal(formatReturnRatio(0),'0.00%');
assert.equal(formatReturnRatio(null),'N/A');
assert.equal(formatReturnRatio(undefined),'N/A');
assert.equal(stakeMoney(0,'EUR'),'0.00 EUR');
assert.equal(stakeMoney(.00000012,'BTC'),'0.00000012 BTC');
assert.equal(stakeMoney(null,'EUR'),'N/A');
assert.equal(stakeMoney(5),'5.00 stake currency');
assert.equal(stakeMoney(5,'<img>'),'5.00 stake currency');
renderGeneralMetrics({final_balance:0,stake_currency:'EUR'},null,{});
assert.equal(nodes.generalMetrics.children[5].children[1].textContent,'0.00 EUR');
"""], check=True)


def test_report_archive_selection(client, test_db, tmp_path, monkeypatch):
    """Match both sections by exact database identity even when orders disagree."""
    import json
    import database
    import CONFIG
    from report_export import StrategyReportExporter
    from portfolio_equity import extract_strategy_result
    monkeypatch.setattr(CONFIG, 'trade_data_jsons_dir', str(tmp_path))
    path = tmp_path / 'combined.json'
    db = database.get_db_connection()
    with db:
        db.execute("UPDATE backtests SET json_file_path = ? WHERE id = 1", (str(path),))
    db.close()
    url = '/api/result/1/json'
    selected = url + '?selected=1'
    target = {'starting_balance': 1000, 'daily_profit': [['2024-01-03', 200]], 'profit_total': .2}
    for reverse in [False, True]:
        ordered = [('Other', {'profit_total': .005}), ('TestStrategy', target)]
        if reverse:
            ordered.reverse()
        data = {'strategy': dict(ordered), 'strategy_comparison': [
            dict(key=k, profit_total_pct=v['profit_total']*100) for k, v in reversed(ordered)]}
        path.write_text(json.dumps(data))
        assert client.get(url).get_json() == data
        result = client.get(selected).get_json()
        assert result['strategy'] == target and result['comparison']['profit_total_pct'] == 20
        assert client.get('/api/result/1/equity-curve').get_json()['final_balance'] == 1200
        assert b'data-strategy="TestStrategy"' in client.get('/report/1').data
        with pytest.raises(ValueError):
            extract_strategy_result(data)
    data['strategy_comparison'] = []
    path.write_text(json.dumps(data))
    assert client.get(selected).get_json()['comparison'] is None
    data['strategy_comparison'] = [{'key': 'TestStrategy'}] * 2
    path.write_text(json.dumps(data))
    assert client.get(selected).status_code == 422
    del data['strategy']['TestStrategy']
    path.write_text(json.dumps(data))
    assert client.get(selected).status_code == 422
    with pytest.raises(ValueError):
        StrategyReportExporter(1, data, None, {'strategy_name': 'TestStrategy'})


@pytest.mark.parametrize('durations,expected', [([], 'N/A'), ([0], '0:00:00'),
                                               ([10, 15, 120], '2:00:00'), ([None, 1500], '1 day, 1:00:00')])
def test_export_trade_duration_and_units(durations, expected):
    """Exercise all outcomes, empty histories and fractional stake currency."""
    from report_export import StrategyReportExporter
    strategy = dict(trades=[dict(trade_duration=d, profit_ratio=-.01) for d in durations],
                    winner_holding_max='0:10:00', stake_currency='BTC', starting_balance=.00000012,
                    final_balance=0)
    report = StrategyReportExporter(1, {'strategy': {'X': strategy}}, None, {'strategy_name': 'X'})
    report._add_trade_statistics_table()
    assert report.doc.tables[-1].rows[-1].cells[1].text == expected
    assert report._format_currency(.00000012) == '0.00000012 BTC'
    del report.strategy_metrics['stake_currency']
    assert report._format_currency(0) == '0.00 stake currency'


def test_word_distinguishes_slice_drawdowns():
    """A median must never be labelled as the maximum."""
    from report_export import StrategyReportExporter
    data = {'time_slicing': {'pass': True, 'dd_median_abs': .1, 'slices': [
        {'thin': False, 'dd_abs': d} for d in (0, .1, .32)] + [{'thin': True, 'dd_abs': .8}]}}
    report = StrategyReportExporter(1, {'strategy': {'A': {}}}, data, {'strategy_name': 'A'})
    report._add_time_slicing_results()
    cells = {r.cells[0].text: r.cells[1].text for r in report.doc.tables[0].rows}
    assert cells['Median Slice Drawdown'] == '10.00%'
    assert cells['Max Slice Drawdown'] == '32.00%'
