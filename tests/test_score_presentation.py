import math

from discord_sender import format_backtest_result_for_discord
from report_export import StrategyReportExporter
from score_presentation import build_score_presentation


def _word_text(exporter):
    exporter._add_cover_page()
    paragraphs = [paragraph.text for paragraph in exporter.doc.paragraphs]
    cells = [cell.text for table in exporter.doc.tables for row in table.rows for cell in row.cells]
    return "\n".join(paragraphs + cells)


def _exporter(score_row):
    strategy_name = "ScoreFixture"
    strategy_metrics = {
        "starting_balance": 1_000.0,
        "final_balance": 1_000.0,
        "profit_total": 0.0,
        "max_drawdown_account": 0.0,
        "winrate": 0.0,
        "total_trades": 0,
        "trades": [],
    }
    return StrategyReportExporter(
        result_id=1,
        strategy_data={"strategy": {strategy_name: strategy_metrics}},
        validation_data=None,
        db_row={
            "strategy_name": strategy_name,
            "timeframe": "1h",
            "timerange": "20240101-20240201",
            **score_row,
        },
    )


def test_zero_score_is_available_and_keeps_rejection_reason():
    presentation = build_score_presentation(
        {
            "performance_score": 0.0,
            "score_grade": "F*",
            "score_status": "rejected",
            "scoring_version": "v2.0",
            "score_deal_breakers_json": '["Trades 12 < 30"]',
        }
    )

    assert presentation == {
        "available": True,
        "status": "rejected",
        "score": 0.0,
        "grade": "F*",
        "version": "v2.0",
        "value_text": "0.00/100",
        "display_text": "F* 0.00/100",
        "reason": "Deal-breaker(s): Trades 12 < 30",
        "deal_breakers": ["Trades 12 < 30"],
        "unavailable_reasons": [],
        "export_text": "F* 0.00/100 (v2.0) — Deal-breaker(s): Trades 12 < 30",
    }


def test_missing_and_non_finite_scores_are_explicitly_unavailable():
    missing = build_score_presentation(
        {
            "performance_score": None,
            "score_grade": None,
            "scoring_version": "v2.0",
            "score_unavailable_reasons_json": '["expectancy_r_coverage"]',
        }
    )
    assert missing["available"] is False
    assert missing["display_text"] == "N/A"
    assert missing["reason"] == "Unavailable: expectancy_r_coverage"

    for value in (math.nan, math.inf, -math.inf):
        assert build_score_presentation(
            {"performance_score": value, "score_grade": "A"}
        )["available"] is False


def test_negative_score_is_not_treated_as_missing():
    presentation = build_score_presentation(
        {"performance_score": -1.25, "score_grade": "F", "scoring_version": "legacy"}
    )
    assert presentation["available"] is True
    assert presentation["display_text"] == "F -1.25/100"


def test_word_and_discord_exports_preserve_zero_score_and_reason():
    score_row = {
        "performance_score": 0.0,
        "score_grade": "F*",
        "score_status": "rejected",
        "scoring_version": "v2.0",
        "score_deal_breakers_json": '["PF 0.80 < 1.0"]',
    }
    word_text = _word_text(_exporter(score_row))
    discord_text = format_backtest_result_for_discord(
        {"strategy_name": "ScoreFixture", "timeframe": "1h", **score_row}
    )

    expected = "F* 0.00/100 (v2.0) — Deal-breaker(s): PF 0.80 < 1.0"
    assert expected in word_text
    assert expected in discord_text


def test_word_export_explains_unavailable_score():
    word_text = _word_text(
        _exporter(
            {
                "performance_score": None,
                "score_grade": None,
                "score_status": "unavailable",
                "scoring_version": "v2.0",
                "score_unavailable_reasons_json": '["expectancy_r_sample_size"]',
            }
        )
    )
    assert "N/A (v2.0) — Unavailable: expectancy_r_sample_size" in word_text
