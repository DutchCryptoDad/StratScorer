from pathlib import Path


def test_report_tab_order_and_analysis_mount_points():
    template = Path("templates/report.html").read_text(encoding="utf-8")
    order = [
        "switchReportTab('trades')", "switchReportTab('regimeStress')",
        "switchReportTab('btcBenchmark')", "switchReportTab('validation')",
        "switchReportTab('ai')", "switchReportTab('notes')",
    ]
    positions = [template.index(item) for item in order]
    assert positions == sorted(positions)
    for element_id in (
        "regimeStressTab", "btcBenchmarkTab", "regimePerformanceChart",
        "costStressChart", "btcGrowthChart", "btcDrawdownChart", "btcRelativeChart",
        "notesTab", "noteReadMode", "noteEditMode", "noteEditor",
    ):
        assert f'id="{element_id}"' in template


def test_report_javascript_uses_lazy_deterministic_endpoints():
    script = Path("static/report.js").read_text(encoding="utf-8")
    assert "/regime-stress" in script
    assert "/btc-benchmark" in script
    assert "loadRegimeStressData(resultId)" in script
    assert "loadBTCBenchmarkData(resultId)" in script
