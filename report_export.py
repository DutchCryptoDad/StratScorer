"""
Word Document Export Module for StratScorer Reports

Generates professional algorithmic trading strategy performance reports
in Word format (.docx) including metrics, charts, and robustness validation.
"""

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import matplotlib
matplotlib.use('Agg')  # Non-interactive backend
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from datetime import datetime, timedelta
import io
import numpy as np
from scoring_preview import preview_lines
from portfolio_equity import build_chart_data, extract_strategy_result
from score_presentation import build_score_presentation, ratio_notes
from extended_report_export import add_periods_to_word, style_word_report


class StrategyReportExporter:
    """Exports strategy performance reports to Word documents."""

    def __init__(self, result_id, strategy_data, validation_data, db_row, ai_analysis_data=None, period_analysis=None):
        """
        Initialize the exporter.

        Args:
            result_id: Database ID of the backtest result
            strategy_data: JSON data from backtest file
            validation_data: Robustness validation results
            db_row: Database row with metadata
            ai_analysis_data: Optional AI analysis results (dict)
        """
        self.result_id = result_id
        self.strategy_data = strategy_data
        self.validation_data = validation_data
        self.db_row = db_row
        self.ai_analysis_data = ai_analysis_data
        self.period_analysis = period_analysis
        self.doc = Document()

        # Extract strategy name and get trades
        self.strategy_name = db_row['strategy_name']
        self.strategy_metrics = extract_strategy_result(self.strategy_data, self.strategy_name)
        self.display_metrics = dict(self.strategy_metrics)
        for key in ratio_notes(self.strategy_metrics):
            self.display_metrics.pop(key, None)
        self.trades = self.strategy_metrics.get("trades") or []
        self.chart_data = build_chart_data(self.strategy_metrics)
        self._setup_document_styles()

    def _setup_document_styles(self):
        """Configure document-wide styles and formatting."""
        style_word_report(self.doc)
        # Set narrow margins
        sections = self.doc.sections
        for section in sections:
            section.top_margin = Inches(0.75)
            section.bottom_margin = Inches(0.75)
            section.left_margin = Inches(0.75)
            section.right_margin = Inches(0.75)

    def _add_table_borders(self, table):
        """Add borders to a table."""
        tbl = table._element
        tblPr = tbl.tblPr
        if tblPr is None:
            tblPr = OxmlElement('w:tblPr')
            tbl.insert(0, tblPr)

        tblBorders = OxmlElement('w:tblBorders')
        for border_name in ['top', 'left', 'bottom', 'right', 'insideH', 'insideV']:
            border = OxmlElement(f'w:{border_name}')
            border.set(qn('w:val'), 'single')
            border.set(qn('w:sz'), '4')
            border.set(qn('w:space'), '0')
            border.set(qn('w:color'), '000000')
            tblBorders.append(border)

        tblPr.append(tblBorders)

    def _format_percentage(self, value, decimals=2):
        """Format a value as percentage."""
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return "N/A"
        try:
            return f"{float(value):.{decimals}f}%"
        except (ValueError, TypeError):
            return "N/A"

    def _format_number(self, value, decimals=2):
        """Format a number with specified decimals."""
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return "N/A"
        try:
            return f"{float(value):.{decimals}f}"
        except (ValueError, TypeError):
            return "N/A"

    def _format_currency(self, value):
        """Show the archived stake unit and preserve sub-cent amounts."""
        if not isinstance(value, (int, float)) or not np.isfinite(value):
            return "N/A"
        unit = str(self.strategy_metrics.get("stake_currency") or "stake currency")
        digits = 8 if unit.upper() in {"BTC", "ETH", "XBT"} or 0 < abs(value) < .01 else 2
        return f"{value:.{digits}f} {unit}"

    def generate_report(self, output_path):
        """
        Generate the complete Word report.

        Args:
            output_path: Path where the .docx file should be saved
        """
        # Cover page
        self._add_cover_page()

        # The AI narrative is already article-like; retain the deterministic legacy overview only
        # when no stored AI review is available.
        if not self.ai_analysis_data:
            self._add_blog_post_section()

        # AI Analysis Section (if available)
        if self.ai_analysis_data:
            self._add_ai_analysis_section()

        # Performance Dashboard
        self._add_performance_dashboard()

        # Charts
        self._add_charts_section()

        if self.period_analysis is not None:
            add_periods_to_word(self.doc, self.period_analysis)

        # Robustness Validation
        self._add_robustness_section()

        # Save document
        self.doc.save(output_path)
        return output_path

    def _add_cover_page(self):
        """Add cover page with executive summary."""
        # Title
        title = self.doc.add_heading(self.db_row['strategy_name'], 0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER

        # Subtitle
        subtitle = self.doc.add_paragraph(f"Result #{self.result_id} · Timeframe: {self.db_row['timeframe']}")
        subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
        subtitle_format = subtitle.runs[0]
        subtitle_format.font.size = Pt(14)
        subtitle_format.font.color.rgb = RGBColor(100, 100, 100)

        # Date range from timerange
        timerange = self.db_row.get('timerange', 'N/A')
        date_info = self.doc.add_paragraph(f"Test Period: {timerange}")
        date_info.alignment = WD_ALIGN_PARAGRAPH.CENTER

        self.doc.add_paragraph()  # Spacing

        # Robustness verdict
        overall_pass = self.validation_data.get('overall_pass', False) if self.validation_data else None

        verdict_para = self.doc.add_paragraph()
        verdict_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        verdict_run = verdict_para.add_run(
            f"Robustness Status: {'✓ PASSED' if overall_pass else '✗ FAILED' if overall_pass is False else 'N/A'}"
        )
        verdict_run.font.size = Pt(16)
        verdict_run.font.bold = True
        if overall_pass:
            verdict_run.font.color.rgb = RGBColor(0, 128, 0)  # Green
        elif overall_pass is False:
            verdict_run.font.color.rgb = RGBColor(200, 0, 0)  # Red

        self.doc.add_paragraph()  # Spacing

        # Key metrics summary
        self.doc.add_heading('Executive Summary', 1)

        # Create summary table
        table = self.doc.add_table(rows=6, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        m = self.display_metrics

        metrics = [
            ('Research Score', build_score_presentation(self.db_row)['export_text']),
            ('Total Return', self._format_percentage(m.get('profit_total', 0) * 100)),
            ('Sharpe Ratio', self._format_number(m.get('sharpe'))),
            ('Max Drawdown', self._format_percentage(m.get('max_drawdown_account', 0) * 100)),
            ('Win Rate', self._format_percentage(m.get('winrate', 0) * 100)),
            ('Total Trades', str(m.get('total_trades', 0)))
        ]

        for i, (label, value) in enumerate(metrics):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = value
            # Make labels bold
            row.cells[0].paragraphs[0].runs[0].font.bold = True

        self.doc.add_page_break()

    def _add_blog_post_section(self):
        """Generate blog post / YouTube transcript style narrative summary."""
        self.doc.add_heading('Strategy Overview - Blog Post / YouTube Transcript', 1)

        m = self.display_metrics

        # Introduction paragraph
        intro = self.doc.add_paragraph()
        intro.add_run("In this comprehensive backtest analysis, we're examining the ").font.size = Pt(11)
        intro.add_run(self.strategy_name).font.bold = True
        intro.add_run(f" trading strategy running on the {self.db_row['timeframe']} timeframe. ").font.size = Pt(11)
        intro.add_run(f"This strategy was backtested over the period from {m.get('backtest_start', 'N/A')} to {m.get('backtest_end', 'N/A')}, ").font.size = Pt(11)
        intro.add_run(f"generating a total of {m.get('total_trades', 0)} trades. ").font.size = Pt(11)
        intro.add_run("Let's dive into the performance metrics and see how this strategy performed.").font.size = Pt(11)

        self.doc.add_paragraph()

        # Performance Overview
        self.doc.add_heading('The Big Picture: Overall Performance', 2)

        total_return = m.get('profit_total', 0) * 100
        sharpe = m.get('sharpe', 0)
        max_dd = m.get('max_drawdown_account', 0) * 100
        win_rate = m.get('winrate', 0) * 100

        # Determine sentiment
        sentiment = "impressive" if total_return > 50 else "solid" if total_return > 20 else "modest" if total_return > 0 else "challenging"

        perf_para = self.doc.add_paragraph()
        perf_para.add_run("The strategy delivered a ").font.size = Pt(11)
        perf_para.add_run(f"{sentiment}").font.bold = True
        perf_para.add_run(f" total return of {self._format_percentage(total_return)} over the backtest period. ").font.size = Pt(11)

        if sharpe:
            sharpe_assessment = "excellent" if sharpe > 2 else "strong" if sharpe > 1.5 else "acceptable" if sharpe > 1 else "below expectations"
            perf_para.add_run(f"From a risk-adjusted perspective, the Sharpe ratio of {self._format_number(sharpe)} is {sharpe_assessment}, ").font.size = Pt(11)
            perf_para.add_run(f"indicating {'strong' if sharpe > 1.5 else 'moderate' if sharpe > 1 else 'weak'} risk-adjusted returns. ").font.size = Pt(11)

        perf_para.add_run(f"However, it's crucial to note that the strategy experienced a maximum drawdown of {self._format_percentage(max_dd)}, ").font.size = Pt(11)

        dd_assessment = "well-managed" if abs(max_dd) < 20 else "moderate" if abs(max_dd) < 35 else "significant"
        perf_para.add_run(f"which is {dd_assessment} and something to carefully consider for position sizing.").font.size = Pt(11)

        self.doc.add_paragraph()

        # Win Rate and Trade Quality
        self.doc.add_heading('Trade Quality and Consistency', 2)

        trade_para = self.doc.add_paragraph()
        trade_para.add_run(f"Looking at trade-level statistics, the strategy achieved a win rate of {self._format_percentage(win_rate)}. ").font.size = Pt(11)

        win_assessment = "exceptional" if win_rate > 65 else "strong" if win_rate > 55 else "balanced" if win_rate > 45 else "conservative"
        trade_para.add_run(f"This {win_assessment} win rate ").font.size = Pt(11)

        profit_factor = m.get('profit_factor', 0)
        if profit_factor:
            pf_assessment = "excellent" if profit_factor > 2 else "solid" if profit_factor > 1.5 else "acceptable" if profit_factor > 1.25 else "marginal"
            trade_para.add_run(f"is complemented by a profit factor of {self._format_number(profit_factor)}, which is {pf_assessment}. ").font.size = Pt(11)
            trade_para.add_run(f"This means that per unit lost, the strategy gained {self._format_number(profit_factor)}. ").font.size = Pt(11)

        avg_trade = m.get('profit_mean', 0) * 100
        trade_para.add_run(f"On average, each trade generated {self._format_percentage(avg_trade)} profit.").font.size = Pt(11)

        self.doc.add_paragraph()

        # Risk Metrics
        self.doc.add_heading('Risk Management Analysis', 2)

        risk_para = self.doc.add_paragraph()
        risk_para.add_run("When it comes to risk management, several key metrics stand out. ").font.size = Pt(11)

        sortino = m.get('sortino', 0)
        if sortino:
            risk_para.add_run(f"The Sortino ratio of {self._format_number(sortino)} ").font.size = Pt(11)
            sortino_note = "shows excellent downside risk management" if sortino > 2 else "indicates solid downside protection" if sortino > 1.5 else "suggests moderate downside management"
            risk_para.add_run(f"{sortino_note}. ").font.size = Pt(11)

        calmar = m.get('calmar', 0)
        if calmar:
            risk_para.add_run(f"The Calmar ratio of {self._format_number(calmar)}, which measures return relative to maximum drawdown, ").font.size = Pt(11)
            calmar_note = "is outstanding" if calmar > 2 else "is respectable" if calmar > 1 else "suggests room for improvement"
            risk_para.add_run(f"{calmar_note}. ").font.size = Pt(11)

        # Get consecutive wins/losses
        max_wins = m.get('max_consecutive_wins', 0)
        max_losses = m.get('max_consecutive_losses', 0)
        risk_para.add_run(f"The strategy showed a maximum consecutive winning streak of {max_wins} trades and a maximum losing streak of {max_losses} trades, ").font.size = Pt(11)
        risk_para.add_run(f"which {'suggests good consistency' if max_losses < 5 else 'indicates potential volatility concerns' if max_losses < 8 else 'highlights significant drawdown risk'}.").font.size = Pt(11)

        self.doc.add_paragraph()

        # Trading Activity
        self.doc.add_heading('Trading Activity and Frequency', 2)

        activity_para = self.doc.add_paragraph()
        total_trades = m.get('total_trades', 0)
        trades_per_day = m.get('trades_per_day', 0)

        activity_para.add_run(f"Over the backtest period, the strategy executed {total_trades} trades, ").font.size = Pt(11)
        activity_para.add_run(f"averaging {self._format_number(trades_per_day)} trades per day. ").font.size = Pt(11)

        frequency_note = "highly active trading approach" if trades_per_day > 5 else "moderate trading frequency" if trades_per_day > 1 else "selective, low-frequency approach"
        activity_para.add_run(f"This represents a {frequency_note}. ").font.size = Pt(11)

        avg_duration = m.get('holding_avg', 'N/A')
        if avg_duration != 'N/A':
            activity_para.add_run(f"The average trade duration was {avg_duration}, ").font.size = Pt(11)

        # Analyze best/worst
        if self.trades:
            best_trade = max((t.get('profit_ratio', 0) for t in self.trades), default=0) * 100
            worst_trade = min((t.get('profit_ratio', 0) for t in self.trades), default=0) * 100
            activity_para.add_run(f"with the best single trade achieving {self._format_percentage(best_trade)} and the worst trade resulting in {self._format_percentage(worst_trade)}.").font.size = Pt(11)

        self.doc.add_paragraph()

        # Conclusion
        self.doc.add_heading('Final Thoughts and Recommendations', 2)

        conclusion_para = self.doc.add_paragraph()

        # Determine overall assessment
        if total_return > 30 and sharpe > 1.5 and abs(max_dd) < 25:
            overall = "strong performer with compelling risk-adjusted returns"
        elif total_return > 15 and sharpe > 1 and abs(max_dd) < 35:
            overall = "solid performer that merits further consideration"
        elif total_return > 0 and sharpe > 0.5:
            overall = "modest performer that may benefit from optimization"
        else:
            overall = "strategy that requires significant refinement before live trading"

        conclusion_para.add_run(f"In conclusion, the {self.strategy_name} strategy on the {self.db_row['timeframe']} timeframe presents as a {overall}. ").font.size = Pt(11)

        # Risk warning
        conclusion_para.add_run("As with any trading strategy, past performance does not guarantee future results, and proper risk management is essential. ").font.size = Pt(11)

        # Robustness mention
        overall_pass = self.validation_data.get('overall_pass') if self.validation_data else None
        if self.validation_data and self.validation_data.get('status') == 'complete':
            conclusion_para.add_run(f"Importantly, this strategy {'passed' if overall_pass else 'failed'} robustness validation testing, ").font.size = Pt(11)
            conclusion_para.add_run(f"which {'provides additional confidence in its stability across different market conditions' if overall_pass else 'suggests caution and further optimization before live deployment'}.").font.size = Pt(11)

        # Call to action for blog/YouTube
        cta_para = self.doc.add_paragraph()
        cta_para.add_run("\n").font.size = Pt(11)
        cta_para.add_run("For more detailed analysis including comprehensive charts, entry/exit signal breakdowns, and robustness validation results, please refer to the complete sections below. ").font.size = Pt(11)
        cta_para.add_run("If you found this analysis helpful, don't forget to like, subscribe, and hit the notification bell for more algorithmic trading strategy reviews!").font.italic = True

        self.doc.add_page_break()

    def _add_ai_analysis_section(self):
        """Add AI expert analysis section if available."""
        if not self.ai_analysis_data:
            return

        self.doc.add_heading('AI Expert Analysis', 1)

        ai = self.ai_analysis_data

        if isinstance(ai.get('narrative'), str):
            for block in ai['narrative'].split('\n\n'):
                text = block.strip()
                if not text:
                    continue
                if text.startswith('#'):
                    clean = text.lstrip('#').strip()
                    self.doc.add_heading(clean, min(3, len(text) - len(text.lstrip('#')) + 1))
                else:
                    self.doc.add_paragraph(text)
            self.doc.add_paragraph(
                'This AI review is advisory. Deterministic StratScorer scores, charts, and '
                'validation gates remain authoritative.'
            )
            self.doc.add_page_break()
            return

        # Overall Assessment
        self.doc.add_heading('Overall Assessment', 2)

        verdict_para = self.doc.add_paragraph()
        verdict_run = verdict_para.add_run(ai.get('overall_verdict', 'Analysis not available'))
        verdict_run.font.size = Pt(12)
        verdict_run.font.bold = True

        self.doc.add_paragraph()

        classification = ai.get('strategy_classification') or {}
        self.doc.add_heading('Strategy Family', 2)
        family = str(classification.get('primary_family') or 'unclassified').replace('_', ' ')
        confidence = float(classification.get('confidence') or 0) * 100
        self.doc.add_paragraph(f"{family} ({confidence:.0f}% AI confidence)")
        if classification.get('subfamily'):
            self.doc.add_paragraph(f"Subfamily: {classification['subfamily']}")
        self.doc.add_paragraph(
            classification.get('rationale') or 'No family rationale was produced.'
        )
        for evidence in classification.get('evidence') or []:
            self.doc.add_paragraph(str(evidence), style='List Bullet')

        # Scores table
        scores_table = self.doc.add_table(rows=3, cols=2)
        scores_table.style = 'Light Grid Accent 1'
        self._add_table_borders(scores_table)

        score_data = [
            ('Performance Score', f"{ai.get('performance_score', 0)}/100"),
            ('Risk Rating', ai.get('risk_rating', 'N/A').upper()),
            ('Tradability Assessment', ai.get('tradability_assessment', 'N/A'))
        ]

        for i, (label, value) in enumerate(score_data):
            row = scores_table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = value
            row.cells[0].paragraphs[0].runs[0].font.bold = True

        self.doc.add_paragraph()

        # Strengths
        strengths = ai.get('strengths', [])
        if strengths:
            self.doc.add_heading('Key Strengths', 2)

            for strength in strengths:
                strength_para = self.doc.add_paragraph(style='List Bullet')
                strength_para.add_run(f"{strength.get('aspect', 'N/A')}").font.bold = True
                strength_para.add_run(f" (Confidence: {int(strength.get('confidence', 0) * 100)}%)\n").font.italic = True
                strength_para.add_run(strength.get('evidence', ''))

        self.doc.add_paragraph()

        # Weaknesses
        weaknesses = ai.get('weaknesses', [])
        if weaknesses:
            self.doc.add_heading('Areas of Concern', 2)

            for weakness in weaknesses:
                weakness_para = self.doc.add_paragraph(style='List Bullet')
                weakness_para.add_run(f"{weakness.get('aspect', 'N/A')}").font.bold = True
                weakness_run = weakness_para.add_run(f" (Confidence: {int(weakness.get('confidence', 0) * 100)}%)\n")
                weakness_run.font.italic = True
                weakness_run.font.color.rgb = RGBColor(200, 0, 0)
                weakness_para.add_run(weakness.get('evidence', ''))

        self.doc.add_paragraph()

        # Recommendations
        recommendations = ai.get('recommendations', [])
        if recommendations:
            self.doc.add_heading('Expert Recommendations', 2)

            # Group by priority
            critical = [r for r in recommendations if r.get('priority') == 'critical']
            high = [r for r in recommendations if r.get('priority') == 'high']
            medium = [r for r in recommendations if r.get('priority') == 'medium']
            low = [r for r in recommendations if r.get('priority') == 'low']

            for priority_group, priority_name, color in [
                (critical, 'CRITICAL', RGBColor(200, 0, 0)),
                (high, 'HIGH', RGBColor(255, 140, 0)),
                (medium, 'MEDIUM', RGBColor(100, 100, 100)),
                (low, 'LOW', RGBColor(150, 150, 150))
            ]:
                if priority_group:
                    for rec in priority_group:
                        rec_para = self.doc.add_paragraph(style='List Bullet')
                        priority_run = rec_para.add_run(f"[{priority_name}] ")
                        priority_run.font.bold = True
                        priority_run.font.color.rgb = color

                        rec_para.add_run(f"{rec.get('action', 'N/A')}\n").font.bold = True
                        rec_para.add_run(f"Category: {rec.get('category', 'N/A').title()} | ")
                        rec_para.add_run(f"Rationale: {rec.get('rationale', 'N/A')}")

        self.doc.add_paragraph()

        # Trading Guidance
        self.doc.add_heading('Trading Guidance', 2)

        guidance_items = [
            ('Optimal Market Conditions', ai.get('optimal_market_conditions', 'N/A')),
            ('Position Sizing Notes', ai.get('position_sizing_notes', 'N/A')),
            ('Monitoring Requirements', ai.get('monitoring_requirements', 'N/A'))
        ]

        for label, content in guidance_items:
            guidance_heading = self.doc.add_paragraph()
            guidance_heading.add_run(f"{label}:\n").font.bold = True
            guidance_heading.add_run(content)
            self.doc.add_paragraph()

        # Risk Factors
        risk_factors = ai.get('risk_factors', [])
        if risk_factors:
            risk_heading = self.doc.add_paragraph()
            risk_heading.add_run("Key Risk Factors to Monitor:\n").font.bold = True
            for factor in risk_factors:
                self.doc.add_paragraph(factor, style='List Bullet')

        self.doc.add_page_break()

    def _add_performance_dashboard(self):
        """Add performance dashboard section with all metrics."""
        self.doc.add_heading('Performance Dashboard', 1)

        # KPI Summary
        self.doc.add_heading('Key Performance Indicators', 2)
        self._add_kpi_table()

        self.doc.add_heading("V3 research preview", 2)
        for line in preview_lines(self.strategy_metrics):
            self.doc.add_paragraph(line)

        # General Metrics
        self.doc.add_heading('General Metrics', 2)
        self._add_general_metrics_table()

        # Trade Statistics
        self.doc.add_heading('Trade Statistics', 2)
        self._add_trade_statistics_table()

        # Best/Worst Analysis
        self.doc.add_heading('Best/Worst Analysis', 2)
        self._add_best_worst_analysis_table()

        # Entry/Exit Analysis
        self.doc.add_heading('Entry/Exit Analysis', 2)
        self._add_entry_exit_tables()

        self.doc.add_page_break()

    def _add_kpi_table(self):
        """Add KPI metrics table."""
        table = self.doc.add_table(rows=8, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        m = self.display_metrics

        kpis = [
            ('Total Return', self._format_percentage(m.get('profit_total', 0) * 100)),
            ('CAGR', self._format_percentage(m.get('cagr', 0) * 100)),
            ('Sharpe Ratio', self._format_number(m.get('sharpe'))),
            ('Sortino Ratio', self._format_number(m.get('sortino'))),
            ('Max Drawdown', self._format_percentage(m.get('max_drawdown_account', 0) * 100)),
            ('Calmar Ratio', self._format_number(m.get('calmar'))),
            ('Profit Factor', self._format_number(m.get('profit_factor'))),
            ('Win Rate', self._format_percentage(m.get('winrate', 0) * 100))
        ]

        for i, (label, value) in enumerate(kpis):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = value
            row.cells[0].paragraphs[0].runs[0].font.bold = True

    def _add_general_metrics_table(self):
        """Add general metrics table."""
        table = self.doc.add_table(rows=9, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        m = self.strategy_metrics  # Use JSON metrics

        # Format backtesting period
        backtest_period = f"{m.get('backtest_start', 'N/A')} - {m.get('backtest_end', 'N/A')}"

        metrics = [
            ('Backtesting Period', backtest_period),
            ('Max Open Trades', str(m.get('max_open_trades', 0))),
            ('Total Trades', str(m.get('total_trades', 0))),
            ('Daily Avg Trades', self._format_number(m.get('trades_per_day'), 2)),
            ('Starting Balance', self._format_currency(m.get('starting_balance'))),
            ('Final Balance', self._format_currency(m.get('final_balance'))),
            ('Absolute Profit', self._format_currency(m.get('profit_total_abs'))),
            ('Total Trade Volume', self._format_currency(m.get('total_volume'))),
            ('Rejected Signals', str(m.get('rejected_signals', 0)))
        ]

        for i, (label, value) in enumerate(metrics):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = str(value)
            row.cells[0].paragraphs[0].runs[0].font.bold = True

    def _add_trade_statistics_table(self):
        """Add trade statistics table."""
        table = self.doc.add_table(rows=9, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        m = self.strategy_metrics  # Use JSON metrics

        # Calculate avg profit from wins and losses
        wins = m.get('wins', 0)
        losses = m.get('losses', 0)

        # Get best and worst trades from trade data
        best_trade = max((t.get('profit_ratio', 0) for t in self.trades), default=0) if self.trades else 0
        worst_trade = min((t.get('profit_ratio', 0) for t in self.trades), default=0) if self.trades else 0

        durations = [trade.get("trade_duration") for trade in self.trades]
        valid = [value for value in durations if isinstance(value, (int, float))
                 and np.isfinite(value) and value >= 0]
        try:
            longest = str(timedelta(minutes=max(valid))) if valid else "N/A"
        except OverflowError:
            longest = "N/A"

        # Calculate average win/loss
        if wins > 0:
            winning_trades = [t for t in self.trades if t.get('profit_ratio', 0) > 0]
            avg_win = sum(t.get('profit_ratio', 0) for t in winning_trades) / wins * 100 if winning_trades else 0
        else:
            avg_win = 0

        if losses > 0:
            losing_trades = [t for t in self.trades if t.get('profit_ratio', 0) <= 0]
            avg_loss = sum(t.get('profit_ratio', 0) for t in losing_trades) / losses * 100 if losing_trades else 0
        else:
            avg_loss = 0

        metrics = [
            ('Avg Profit per Trade', self._format_percentage(m.get('profit_mean', 0) * 100)),
            ('Avg Win', self._format_percentage(avg_win)),
            ('Avg Loss', self._format_percentage(avg_loss)),
            ('Best Trade', self._format_percentage(best_trade * 100)),
            ('Worst Trade', self._format_percentage(worst_trade * 100)),
            ('Max Consecutive Wins', str(m.get('max_consecutive_wins', 0))),
            ('Max Consecutive Losses', str(m.get('max_consecutive_losses', 0))),
            ('Avg Trade Duration', m.get('holding_avg', 'N/A')),
            ('Max Trade Duration', longest)
        ]

        for i, (label, value) in enumerate(metrics):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = str(value)
            row.cells[0].paragraphs[0].runs[0].font.bold = True

    def _add_best_worst_analysis_table(self):
        """Add best/worst analysis table."""
        table = self.doc.add_table(rows=10, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        m = self.strategy_metrics  # Use JSON metrics

        # Get best and worst trades from trade data
        best_trade = max((t.get('profit_ratio', 0) for t in self.trades), default=0) if self.trades else 0
        worst_trade = min((t.get('profit_ratio', 0) for t in self.trades), default=0) if self.trades else 0

        # Get best and worst pairs from JSON
        best_pair = m.get('best_pair', {})
        worst_pair = m.get('worst_pair', {})
        best_pair_display = f"{best_pair.get('key', 'N/A')} ({best_pair.get('profit_total_pct', 0):.2f}%)"
        worst_pair_display = f"{worst_pair.get('key', 'N/A')} ({worst_pair.get('profit_total_pct', 0):.2f}%)"

        # Calculate drawdown duration
        drawdown_start = m.get('drawdown_start')
        drawdown_end = m.get('drawdown_end')
        if drawdown_start and drawdown_end:
            from datetime import datetime
            start = datetime.fromisoformat(drawdown_start.replace('Z', '+00:00'))
            end = datetime.fromisoformat(drawdown_end.replace('Z', '+00:00'))
            days = (end - start).days
            drawdown_duration = f"{days} days"
        else:
            drawdown_duration = "N/A"

        def daily_return(ratio):
            return self._format_percentage(ratio * 100) if isinstance(ratio, (float, int)) and np.isfinite(ratio) else "N/A"

        # Get days win/draw/lose
        winning_days = m.get('winning_days', 0)
        draw_days = m.get('draw_days', 0)
        losing_days = m.get('losing_days', 0)

        metrics = [
            ('Best Pair', best_pair_display),
            ('Worst Pair', worst_pair_display),
            ('Best Trade', self._format_percentage(best_trade * 100)),
            ('Worst Trade', self._format_percentage(worst_trade * 100)),
            ('Best Day (sum of trade returns)', daily_return(m.get('backtest_best_day'))),
            ('Worst Day (sum of trade returns)', daily_return(m.get('backtest_worst_day'))),
            ('Best Day (realized portfolio)', daily_return(self.chart_data.get('best_day_ratio'))),
            ('Worst Day (realized portfolio)', daily_return(self.chart_data.get('worst_day_ratio'))),
            ('Days Win / Draw / Lose', f"{winning_days} / {draw_days} / {losing_days}"),
            ('Max Drawdown Duration', drawdown_duration)
        ]

        for i, (label, value) in enumerate(metrics):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = str(value)
            row.cells[0].paragraphs[0].runs[0].font.bold = True

    def _add_entry_exit_tables(self):
        """Add entry tags and exit reasons tables."""
        if not self.trades:
            self.doc.add_paragraph("No trade data available for entry/exit analysis.")
            return

        # Analyze entry tags
        entry_stats = {}
        exit_stats = {}

        for trade in self.trades:
            # Entry tags
            entry_tag = trade.get('enter_tag', 'unknown')
            profit = trade.get('profit_ratio', 0) * 100  # Convert to percentage

            if entry_tag not in entry_stats:
                entry_stats[entry_tag] = {'count': 0, 'total_profit': 0}
            entry_stats[entry_tag]['count'] += 1
            entry_stats[entry_tag]['total_profit'] += profit

            # Exit reasons
            exit_reason = trade.get('exit_reason', 'unknown')
            if exit_reason not in exit_stats:
                exit_stats[exit_reason] = {'count': 0, 'total_profit': 0}
            exit_stats[exit_reason]['count'] += 1
            exit_stats[exit_reason]['total_profit'] += profit

        # Entry Tags Table
        self.doc.add_heading('Entry Tags', 3)
        if entry_stats:
            table = self.doc.add_table(rows=len(entry_stats) + 1, cols=3)
            table.style = 'Light Grid Accent 1'
            self._add_table_borders(table)

            # Header
            header = table.rows[0]
            header.cells[0].text = 'Tag'
            header.cells[1].text = 'Count'
            header.cells[2].text = 'Avg Profit'
            for cell in header.cells:
                cell.paragraphs[0].runs[0].font.bold = True

            # Data rows
            for i, (tag, stats) in enumerate(sorted(entry_stats.items(), key=lambda x: x[1]['count'], reverse=True), 1):
                row = table.rows[i]
                row.cells[0].text = tag
                row.cells[1].text = str(stats['count'])
                avg_profit = stats['total_profit'] / stats['count']
                row.cells[2].text = self._format_percentage(avg_profit)

        self.doc.add_paragraph()  # Spacing

        # Exit Reasons Table
        self.doc.add_heading('Exit Reasons', 3)
        if exit_stats:
            table = self.doc.add_table(rows=len(exit_stats) + 1, cols=3)
            table.style = 'Light Grid Accent 1'
            self._add_table_borders(table)

            # Header
            header = table.rows[0]
            header.cells[0].text = 'Reason'
            header.cells[1].text = 'Count'
            header.cells[2].text = 'Avg Profit'
            for cell in header.cells:
                cell.paragraphs[0].runs[0].font.bold = True

            # Data rows
            for i, (reason, stats) in enumerate(sorted(exit_stats.items(), key=lambda x: x[1]['count'], reverse=True), 1):
                row = table.rows[i]
                row.cells[0].text = reason
                row.cells[1].text = str(stats['count'])
                avg_profit = stats['total_profit'] / stats['count']
                row.cells[2].text = self._format_percentage(avg_profit)

    def _add_charts_section(self):
        """Add all performance charts."""
        self.doc.add_heading('Performance Charts', 1)

        # Generate and add charts
        self._add_equity_curve_chart()
        self._add_drawdown_chart()
        self._add_monthly_performance_chart()
        self._add_distribution_charts()
        self._add_duration_distribution_chart()
        self._add_entry_exit_pie_charts()
        self._add_entry_exit_stacked_chart()
        self._add_signal_profitability_charts()
        self._add_pair_performance_chart()

        self.doc.add_page_break()

    def _add_equity_curve_chart(self):
        """Generate the shared realized daily portfolio-equity chart."""
        self.doc.add_heading('Realized Portfolio Equity', 2)
        points = self.chart_data.get('equity_curve', [])
        if len(points) < 2:
            self.doc.add_paragraph("Insufficient data for equity curve.")
            return

        dates = [datetime.fromisoformat(point['date'].replace('Z', '+00:00')) for point in points]
        equity = [point['balance'] for point in points]

        fig, ax = plt.subplots(figsize=(12, 5))
        ax.plot(dates, equity, linewidth=2, color='#2E86AB')
        ax.fill_between(dates, equity, alpha=0.3, color='#2E86AB')
        ax.set_xlabel('Date', fontsize=10)
        currency = self.chart_data.get('methodology', {}).get('currency') or 'stake currency'
        ax.set_ylabel(f'Equity ({currency})', fontsize=10)
        ax.set_title('Realized Daily Portfolio Equity', fontsize=12, fontweight='bold')
        ax.grid(True, alpha=0.3)
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        plt.xticks(rotation=45)
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()
        methodology = self.chart_data.get('methodology', {})
        self.doc.add_paragraph(
            f"Method {self.chart_data.get('schema_version')}: {methodology.get('label')}. "
            "Freqtrade's engine summary remains authoritative for intratrade/open-position drawdown."
        )
        for warning in self.chart_data.get('warnings', []):
            self.doc.add_paragraph(f"Warning: {warning}", style='List Bullet')

    def _add_drawdown_chart(self):
        """Generate drawdown from the same serialized chart contract as the browser."""
        self.doc.add_heading('Realized Drawdown', 2)
        points = self.chart_data.get('drawdown', {}).get('curve', [])
        if len(points) < 2:
            self.doc.add_paragraph("Insufficient data for drawdown chart.")
            return
        dates = [datetime.fromisoformat(point['date'].replace('Z', '+00:00')) for point in points]
        drawdown = [-point['drawdown'] for point in points]

        # Create chart
        fig, ax = plt.subplots(figsize=(12, 4))
        ax.fill_between(
            dates,
            drawdown,
            0,
            where=[value <= 0 for value in drawdown],
            alpha=0.7,
            color='#A23B72',
            label='Drawdown',
        )
        ax.set_xlabel('Date', fontsize=10)
        ax.set_ylabel('Drawdown (%)', fontsize=10)
        ax.set_title('Realized Daily Drawdown', fontsize=12, fontweight='bold')
        ax.grid(True, alpha=0.3)
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        plt.xticks(rotation=45)
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()
        engine = self.chart_data.get('engine_drawdown', {})
        if engine.get('value') is not None:
            self.doc.add_paragraph(
                f"Freqtrade engine max drawdown ({engine.get('field')}): "
                f"{engine['value'] * 100:.2f}%. Realized reconstruction: "
                f"{(engine.get('reconstructed_realized') or 0) * 100:.2f}%."
            )

    def _add_monthly_performance_chart(self):
        """Generate monthly portfolio returns from start-of-month realized equity."""
        self.doc.add_heading('Monthly Portfolio Performance', 2)
        monthly = self.chart_data.get('monthly_returns', [])
        if not monthly:
            self.doc.add_paragraph("No monthly data available.")
            return

        months = [item['month'] for item in monthly]
        returns = [item['return_pct'] or 0 for item in monthly]
        colors = ['#06A77D' if r >= 0 else '#D62246' for r in returns]

        fig, ax = plt.subplots(figsize=(12, 5))
        ax.bar(range(len(months)), returns, color=colors)
        ax.set_xlabel('Month', fontsize=10)
        ax.set_ylabel('Return (%)', fontsize=10)
        ax.set_title('Monthly Realized Portfolio Returns', fontsize=12, fontweight='bold')
        ax.axhline(y=0, color='black', linestyle='-', linewidth=0.5)
        ax.grid(True, alpha=0.3, axis='y')
        ax.set_xticks(range(0, len(months), max(1, len(months)//12)))
        ax.set_xticklabels([months[i] for i in range(0, len(months), max(1, len(months)//12))], rotation=45)
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()  # Spacing

    def _add_distribution_charts(self):
        """Generate and add trade distribution charts."""
        self.doc.add_heading('Trade Distribution', 2)

        if not self.trades:
            self.doc.add_paragraph("No trade data available for distribution charts.")
            return

        # Get profit ratios
        profits = [trade.get('profit_ratio', 0) * 100 for trade in self.trades]

        # Create histogram
        fig, ax = plt.subplots(figsize=(12, 5))
        ax.hist(profits, bins=30, color='#2E86AB', alpha=0.7, edgecolor='black')
        ax.set_xlabel('Profit (%)', fontsize=10)
        ax.set_ylabel('Frequency', fontsize=10)
        ax.set_title('Trade Profit Distribution', fontsize=12, fontweight='bold')
        ax.axvline(x=0, color='red', linestyle='--', linewidth=1)
        ax.grid(True, alpha=0.3)
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()  # Spacing

    def _add_duration_distribution_chart(self):
        """Generate and add trade duration distribution chart."""
        self.doc.add_heading('Trade Duration Distribution', 2)

        if not self.trades:
            self.doc.add_paragraph("No trade data available for duration chart.")
            return

        # Get trade durations in minutes
        durations = [trade.get('trade_duration', 0) for trade in self.trades if trade.get('trade_duration')]

        if not durations:
            self.doc.add_paragraph("No duration data available.")
            return

        # Create histogram
        fig, ax = plt.subplots(figsize=(12, 5))
        ax.hist(durations, bins=50, color='#2E86AB', alpha=0.7, edgecolor='black')
        ax.set_xlabel('Duration (minutes)', fontsize=10)
        ax.set_ylabel('Frequency', fontsize=10)
        ax.set_title('Trade Duration Distribution', fontsize=12, fontweight='bold')
        ax.grid(True, alpha=0.3)
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()  # Spacing

    def _add_entry_exit_pie_charts(self):
        """Generate and add entry/exit signals distribution pie charts."""
        self.doc.add_heading('Entry/Exit Signals Distribution', 2)

        if not self.trades:
            self.doc.add_paragraph("No trade data available for signal distribution.")
            return

        # Process entry tags
        entry_stats = {}
        for trade in self.trades:
            entry_tag = trade.get('enter_tag', 'unknown')
            if entry_tag not in entry_stats:
                entry_stats[entry_tag] = 0
            entry_stats[entry_tag] += 1

        # Process exit reasons
        exit_stats = {}
        for trade in self.trades:
            exit_reason = trade.get('exit_reason', 'unknown')
            if exit_reason not in exit_stats:
                exit_stats[exit_reason] = 0
            exit_stats[exit_reason] += 1

        # Create side-by-side pie charts
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))

        # Entry signals pie chart
        if entry_stats:
            labels1 = list(entry_stats.keys())
            sizes1 = list(entry_stats.values())
            ax1.pie(sizes1, labels=labels1, autopct='%1.1f%%', startangle=90)
            ax1.set_title('Entry Signals', fontsize=11, fontweight='bold')

        # Exit reasons pie chart
        if exit_stats:
            labels2 = list(exit_stats.keys())
            sizes2 = list(exit_stats.values())
            ax2.pie(sizes2, labels=labels2, autopct='%1.1f%%', startangle=90)
            ax2.set_title('Exit Reasons', fontsize=11, fontweight='bold')

        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()  # Spacing

    def _add_entry_exit_stacked_chart(self):
        """Generate and add entry/exit signal relationship as a heatmap."""
        self.doc.add_heading('Entry/Exit Signal Relationship', 2)

        if not self.trades:
            self.doc.add_paragraph("No trade data available for signal relationship.")
            return

        # Aggregate flows for heatmap
        flow_counts = {}
        all_entries = set()
        all_exits = set()
        
        for trade in self.trades:
            entry_tag = trade.get('enter_tag', 'unknown')
            exit_reason = trade.get('exit_reason', 'unknown')
            key = (entry_tag, exit_reason)
            flow_counts[key] = flow_counts.get(key, 0) + 1
            all_entries.add(entry_tag)
            all_exits.add(exit_reason)

        # Sort for consistent display
        entry_nodes = sorted(list(all_entries))
        exit_nodes = sorted(list(all_exits))

        # Create matrix
        matrix = np.zeros((len(entry_nodes), len(exit_nodes)))
        for (entry, exit_), count in flow_counts.items():
            i = entry_nodes.index(entry)
            j = exit_nodes.index(exit_)
            matrix[i, j] = count

        # Create heatmap
        fig, ax = plt.subplots(figsize=(12, max(6, len(entry_nodes) * 0.4)))
        im = ax.imshow(matrix, cmap='YlOrRd', aspect='auto')

        # Set ticks and labels
        ax.set_xticks(np.arange(len(exit_nodes)))
        ax.set_yticks(np.arange(len(entry_nodes)))
        ax.set_xticklabels(exit_nodes, rotation=45, ha='right')
        ax.set_yticklabels(entry_nodes)

        # Add colorbar
        cbar = plt.colorbar(im, ax=ax)
        cbar.set_label('Number of Trades', rotation=270, labelpad=20)

        # Add text annotations
        for i in range(len(entry_nodes)):
            for j in range(len(exit_nodes)):
                value = int(matrix[i, j])
                if value > 0:
                    ax.text(j, i, str(value), ha="center", va="center",
                                   color="white" if value > matrix.max() / 2 else "black",
                                   fontsize=9, fontweight='bold')

        ax.set_xlabel('Exit Reason', fontsize=11, fontweight='bold')
        ax.set_ylabel('Entry Signal', fontsize=11, fontweight='bold')
        ax.set_title('Entry → Exit Flow Heatmap', fontsize=12, fontweight='bold')
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()  # Spacing

    def _add_signal_profitability_charts(self):
        """Generate and add total profit by entry signal and exit reason charts."""
        self.doc.add_heading('Signal Profitability Analysis', 2)

        if not self.trades:
            self.doc.add_paragraph("No trade data available for profitability analysis.")
            return

        # Calculate total profit by entry signal
        entry_profits = {}
        for trade in self.trades:
            entry_tag = trade.get('enter_tag', 'unknown')
            profit_abs = trade.get('profit_abs', 0)

            if entry_tag not in entry_profits:
                entry_profits[entry_tag] = 0
            entry_profits[entry_tag] += profit_abs

        # Calculate total profit by exit reason
        exit_profits = {}
        for trade in self.trades:
            exit_reason = trade.get('exit_reason', 'unknown')
            profit_abs = trade.get('profit_abs', 0)

            if exit_reason not in exit_profits:
                exit_profits[exit_reason] = 0
            exit_profits[exit_reason] += profit_abs

        # Create side-by-side bar charts
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4))

        # Entry signal profitability
        if entry_profits:
            tags = list(entry_profits.keys())
            profits = list(entry_profits.values())
            colors1 = ['green' if p > 0 else 'red' for p in profits]
            ax1.bar(tags, profits, color=colors1, alpha=0.7)
            ax1.set_xlabel('Entry Signal', fontsize=10)
            ax1.set_ylabel('Total Profit', fontsize=10)
            ax1.set_title('Total Profit by Entry Signal', fontsize=11, fontweight='bold')
            ax1.axhline(y=0, color='black', linestyle='-', linewidth=0.5)
            ax1.grid(True, alpha=0.3, axis='y')
            plt.setp(ax1.xaxis.get_majorticklabels(), rotation=45, ha='right')

        # Exit reason profitability
        if exit_profits:
            reasons = list(exit_profits.keys())
            profits = list(exit_profits.values())
            colors2 = ['green' if p > 0 else 'red' for p in profits]
            ax2.bar(reasons, profits, color=colors2, alpha=0.7)
            ax2.set_xlabel('Exit Reason', fontsize=10)
            ax2.set_ylabel('Total Profit', fontsize=10)
            ax2.set_title('Total Profit by Exit Reason', fontsize=11, fontweight='bold')
            ax2.axhline(y=0, color='black', linestyle='-', linewidth=0.5)
            ax2.grid(True, alpha=0.3, axis='y')
            plt.setp(ax2.xaxis.get_majorticklabels(), rotation=45, ha='right')

        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()  # Spacing

    def _add_pair_performance_chart(self):
        """Generate and add pair performance comparison chart."""
        self.doc.add_heading('Pair Performance', 2)

        # Get pair performance from JSON
        m = self.strategy_metrics
        results_per_pair = m.get('results_per_pair', [])

        if not results_per_pair:
            self.doc.add_paragraph("No pair performance data available.")
            return

        # Extract pairs and their total profit
        pairs = [item['key'] for item in results_per_pair]
        profits = [item['profit_total_abs'] for item in results_per_pair]

        # Sort by profit
        sorted_data = sorted(zip(pairs, profits), key=lambda x: x[1], reverse=True)
        pairs, profits = zip(*sorted_data) if sorted_data else ([], [])

        # Limit to top 20 pairs for readability
        if len(pairs) > 20:
            pairs = pairs[:20]
            profits = profits[:20]

        # Create horizontal bar chart
        fig, ax = plt.subplots(figsize=(12, max(6, len(pairs) * 0.3)))
        colors = ['green' if p > 0 else 'red' for p in profits]
        ax.barh(pairs, profits, color=colors, alpha=0.7)
        ax.set_xlabel('Total Profit', fontsize=10)
        ax.set_ylabel('Trading Pair', fontsize=10)
        ax.set_title('Pair Performance (Top 20)', fontsize=12, fontweight='bold')
        ax.axvline(x=0, color='black', linestyle='-', linewidth=0.5)
        ax.grid(True, alpha=0.3, axis='x')
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()  # Spacing

    def _add_robustness_section(self):
        """Add robustness validation section."""
        self.doc.add_heading('Robustness Validation', 1)

        if not self.validation_data:
            self.doc.add_paragraph("Robustness validation data not available.")
            return

        status = self.validation_data.get('status')
        self.doc.add_paragraph(
            f"Schema: {self.validation_data.get('schema_version', 'unknown')} | "
            f"Method: {self.validation_data.get('method_version', 'unknown')}"
        )
        for limitation in self.validation_data.get('limitations', []):
            self.doc.add_paragraph(f"Limitation: {limitation}", style='List Bullet')
        if status != 'complete':
            self.doc.add_paragraph(
                "Robustness status: UNAVAILABLE. No pass/fail claim is made because "
                "the required portfolio-equity inputs are incomplete."
            )
            return

        # Overall verdict
        overall_pass = self.validation_data.get('overall_pass')
        verdict_para = self.doc.add_paragraph()
        verdict_run = verdict_para.add_run(
            f"Overall Result: {'✓ PASSED' if overall_pass else '✗ FAILED'}"
        )
        verdict_run.font.size = Pt(14)
        verdict_run.font.bold = True
        if overall_pass:
            verdict_run.font.color.rgb = RGBColor(0, 128, 0)
        else:
            verdict_run.font.color.rgb = RGBColor(200, 0, 0)

        self.doc.add_paragraph()

        # Three test stack results
        self._add_time_slicing_results()
        self._add_monte_carlo_results()
        self._add_rolling_underwater_results()

        # Add interpretation guide
        self.doc.add_heading('How to Interpret These Results', 2)
        interpretation = [
            "Overall: Must pass all three tests to be considered robust.",
            "Time-Slicing: Checks stability across time periods.",
            "Monte Carlo: Resamples blocks of realized daily portfolio returns.",
            "Rolling & Underwater: Evaluates sustained performance over time."
        ]
        for line in interpretation:
            self.doc.add_paragraph(line, style='List Bullet')

    def _add_time_slicing_results(self):
        """Add time slicing test results."""
        self.doc.add_heading('Time-Slicing Test', 2)

        ts_data = self.validation_data.get('time_slicing', {})
        passed = ts_data.get('pass', False)
        eligible = [v for v in ts_data.get('slices', []) if not v['thin']]
        worst = max((v['dd_abs'] * 100 for v in eligible), default=None)
        share = self._format_percentage(ts_data.get('profit_share_max', 0) * 100)
        if eligible and not any(v.get('profit_abs', 0) > 0 for v in eligible):
            share = 'No positive slices'

        # Status
        status_para = self.doc.add_paragraph()
        status_run = status_para.add_run(f"Status: {'✓ PASSED' if passed else '✗ FAILED'}")
        status_run.font.bold = True
        status_run.font.color.rgb = RGBColor(0, 128, 0) if passed else RGBColor(200, 0, 0)

        # Metrics table
        table = self.doc.add_table(rows=5, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        metrics = [
            ('Profitable Slices', self._format_percentage(ts_data.get('frac_profitable', 0) * 100)),
            ('Largest Slice Profit %', share),
            ('Median Slice Drawdown', self._format_percentage(ts_data.get('dd_median_abs', 0) * 100)),
            ('Max Slice Drawdown', self._format_percentage(worst)),
            ('Flags', ', '.join(ts_data.get('flags', [])) if ts_data.get('flags') else 'None')
        ]

        for i, (label, value) in enumerate(metrics):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = str(value)
            row.cells[0].paragraphs[0].runs[0].font.bold = True

        self.doc.add_paragraph()

    def _add_monte_carlo_results(self):
        """Add Monte Carlo test results."""
        self.doc.add_heading('Monte Carlo Test', 2)

        mc_data = self.validation_data.get('monte_carlo', {})
        passed = mc_data.get('pass', False)

        # Status
        status_para = self.doc.add_paragraph()
        status_run = status_para.add_run(f"Status: {'✓ PASSED' if passed else '✗ FAILED'}")
        status_run.font.bold = True
        status_run.font.color.rgb = RGBColor(0, 128, 0) if passed else RGBColor(200, 0, 0)

        # Metrics table
        table = self.doc.add_table(rows=6, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        metrics = [
            ('Realized Daily Max DD', self._format_percentage(mc_data.get('dd_hist_abs', 0) * 100)),
            ('MC p95 DD', self._format_percentage(mc_data.get('dd_mc_95', 0) * 100)),
            ('MC p99 DD', self._format_percentage(mc_data.get('dd_mc_99', 0) * 100)),
            ('MC Losing Streak p95', str(int(mc_data.get('ls_mc_95', 0)))),
            ('Block Length', str(mc_data.get('block_len', 0))),
            ('Flags', ', '.join(mc_data.get('flags', [])) if mc_data.get('flags') else 'None')
        ]

        for i, (label, value) in enumerate(metrics):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = str(value)
            row.cells[0].paragraphs[0].runs[0].font.bold = True

        self.doc.add_paragraph()

        # Add Monte Carlo visualizations
        self._add_monte_carlo_equity_chart()
        self._add_monte_carlo_drawdown_histogram()
        self._add_monte_carlo_losing_streak_histogram()

    def _add_monte_carlo_equity_chart(self):
        """Render compact Monte Carlo equity percentile bands."""
        mc_data = self.validation_data.get('monte_carlo', {})
        percentiles = mc_data.get('equity_percentiles', {})
        steps = percentiles.get('steps', [])
        if not steps:
            return

        fig, ax = plt.subplots(figsize=(12, 5))
        p05 = percentiles.get('p05', [])
        p50 = percentiles.get('p50', [])
        p95 = percentiles.get('p95', [])
        ax.fill_between(steps, p05, p95, color='#3b82f6', alpha=0.15, label='5th–95th percentile')
        ax.plot(steps, p05, color='#ef4444', linestyle='--', linewidth=2, label='5th Percentile')
        ax.plot(steps, p50, color='#f59e0b', linewidth=2, label='Median')
        ax.plot(steps, p95, color='#22c55e', linestyle='--', linewidth=2, label='95th Percentile')

        ax.set_xlabel('Daily Portfolio Observation', fontsize=10)
        ax.set_ylabel('Equity Multiplier', fontsize=10)
        ax.set_title('Monte Carlo: Daily Portfolio Equity Percentiles', fontsize=12, fontweight='bold')
        ax.grid(True, alpha=0.3)
        ax.legend(loc='best')
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()

    def _add_monte_carlo_drawdown_histogram(self):
        """Render the compact server-produced drawdown histogram."""
        mc_data = self.validation_data.get('monte_carlo', {})
        histogram = mc_data.get('dd_histogram', {})
        centers = histogram.get('centers', [])
        counts = histogram.get('counts', [])
        dd_hist_abs = mc_data.get('dd_hist_abs', 0)
        if not centers:
            return

        fig, ax = plt.subplots(figsize=(12, 5))
        width = (centers[1] - centers[0]) * 0.9 if len(centers) > 1 else 0.01
        ax.bar(centers, counts, width=width, color='#22c55e', alpha=0.7, edgecolor='black')
        ax.axvline(dd_hist_abs, color='#ef4444', linestyle='--', linewidth=2, label=f'Realized daily DD: {dd_hist_abs*100:.1f}%')

        ax.set_xlabel('Drawdown', fontsize=10)
        ax.set_ylabel('Frequency', fontsize=10)
        ax.set_title('Monte Carlo: Drawdown Distribution', fontsize=12, fontweight='bold')
        ax.grid(True, alpha=0.3)
        ax.legend(loc='upper left')
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()

    def _add_monte_carlo_losing_streak_histogram(self):
        """Render the compact losing-day-streak histogram."""
        mc_data = self.validation_data.get('monte_carlo', {})
        histogram = mc_data.get('ls_histogram', {})
        centers = histogram.get('centers', [])
        counts = histogram.get('counts', [])
        ls_mc_95 = mc_data.get('ls_mc_95', 0)
        if not centers:
            return

        fig, ax = plt.subplots(figsize=(12, 5))
        width = (centers[1] - centers[0]) * 0.9 if len(centers) > 1 else 0.8
        ax.bar(centers, counts, width=width, color='#f59e0b', alpha=0.7, edgecolor='black')
        ax.axvline(ls_mc_95, color='#ef4444', linestyle='--', linewidth=2, label=f'p95: {int(ls_mc_95)} losing days')
        ax.set_xlabel('Consecutive Losing Daily Observations', fontsize=10)
        ax.set_ylabel('Frequency', fontsize=10)
        ax.set_title('Monte Carlo: Losing Streak Distribution', fontsize=12, fontweight='bold')
        ax.grid(True, alpha=0.3)
        ax.legend(loc='upper left')
        plt.tight_layout()

        # Save to buffer and add to document
        img_buffer = io.BytesIO()
        plt.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
        img_buffer.seek(0)
        self.doc.add_picture(img_buffer, width=Inches(7))
        plt.close()

        self.doc.add_paragraph()

    def _add_rolling_underwater_results(self):
        """Add rolling & underwater test results."""
        self.doc.add_heading('Rolling & Underwater Test', 2)

        rw_data = self.validation_data.get('rolling_underwater', {})
        passed = rw_data.get('pass', False)

        # Status
        status_para = self.doc.add_paragraph()
        status_run = status_para.add_run(f"Status: {'✓ PASSED' if passed else '✗ FAILED'}")
        status_run.font.bold = True
        status_run.font.color.rgb = RGBColor(0, 128, 0) if passed else RGBColor(200, 0, 0)

        # Metrics table
        table = self.doc.add_table(rows=5, cols=2)
        table.style = 'Light Grid Accent 1'
        self._add_table_borders(table)

        metrics = [
            ('Profitable Windows %', self._format_percentage(rw_data.get('frac_profitable', 0) * 100)),
            ('Max Consecutive Non-Positive', str(rw_data.get('max_consec_neg', 0))),
            ('Max Underwater Months', self._format_number(rw_data.get('uw_max_duration_months', 0), 1)),
            ('Underwater Fraction', self._format_percentage(rw_data.get('uw_time_fraction', 0) * 100)),
            ('Flags', ', '.join(rw_data.get('flags', [])) if rw_data.get('flags') else 'None')
        ]

        for i, (label, value) in enumerate(metrics):
            row = table.rows[i]
            row.cells[0].text = label
            row.cells[1].text = str(value)
            row.cells[0].paragraphs[0].runs[0].font.bold = True


def export_strategy_report(result_id, strategy_data, validation_data, db_row, output_path,
                           ai_analysis_data=None, period_analysis=None):
    """
    Main entry point for exporting a strategy report.

    Args:
        result_id: Database ID of the backtest result
        strategy_data: JSON data from backtest file
        validation_data: Robustness validation results
        db_row: Database row with metadata
        output_path: Where to save the .docx file
        ai_analysis_data: Optional AI analysis results (dict)

    Returns:
        Path to the generated document
    """
    exporter = StrategyReportExporter(
        result_id, strategy_data, validation_data, db_row, ai_analysis_data, period_analysis
    )
    return exporter.generate_report(output_path)
