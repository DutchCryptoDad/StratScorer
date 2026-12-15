/**
 * Backtest Report Analysis Engine & UI Logic
 */

// Global state for blog post generation
window.currentValidationData = null;
window.currentStrategyData = null;
window.currentComparisonData = null;
window.currentActivityData = null;
window.currentRegimeStressData = null;
window.currentBTCBenchmarkData = null;
window.currentPersonalNote = '';
window.currentPersonalNoteHtml = '';
window.personalNoteLoaded = false;

document.addEventListener('DOMContentLoaded', () => {
    const resultId = document.getElementById('resultId').value;
    loadReportData(resultId);
    loadValidationData(resultId);
    loadActivityData(resultId);
    const activityFilters = document.getElementById('activityFilters');
    if (activityFilters) {
        activityFilters.addEventListener('submit', event => {
            event.preventDefault();
            loadActivityData(resultId, true);
        });
    }
});

/**
 * Export report to Word document
 */
async function exportToWord() {
    const resultId = document.getElementById('resultId').value;
    const exportBtn = document.getElementById('exportBtn');

    // Disable button and show loading state
    exportBtn.disabled = true;
    exportBtn.textContent = '⏳ Generating...';

    try {
        const query = window.StratScorerPeriods?.exportQuery();
        const response = await fetch(`/api/result/${resultId}/export-word${query ? '?' + query : ''}`);

        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || 'Export failed');
        }

        // Get the blob from response
        const blob = await response.blob();

        // Create download link
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;

        // Get filename from Content-Disposition header or use default
        const contentDisposition = response.headers.get('Content-Disposition');
        let filename = 'strategy_report.docx';
        if (contentDisposition) {
            const matches = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/.exec(contentDisposition);
            if (matches && matches[1]) {
                filename = matches[1].replace(/['"]/g, '');
            }
        }

        a.download = filename;
        document.body.appendChild(a);
        a.click();

        // Cleanup
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);

        // Reset button
        exportBtn.disabled = false;
        exportBtn.textContent = '✅ Export to Word';

        // Reset button text after 2 seconds
        setTimeout(() => {
            exportBtn.textContent = '📄 Export to Word';
        }, 2000);

    } catch (error) {
        console.error('Export error:', error);
        alert(`Export failed: ${error.message}`);

        // Reset button
        exportBtn.disabled = false;
        exportBtn.textContent = '📄 Export to Word';
    }
}

/**
 * Download backtest JSON file
 */
async function downloadBacktestJSON() {
    const resultId = document.getElementById('resultId').value;
    const downloadBtn = document.getElementById('downloadJsonBtn');

    // Disable button and show loading state
    downloadBtn.disabled = true;
    downloadBtn.textContent = '⏳ Downloading...';

    try {
        const response = await fetch(`/api/result/${resultId}/json`);

        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || 'Download failed');
        }

        // Get the blob from response
        const blob = await response.blob();

        // Create download link
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;

        // Get filename from Content-Disposition header or use default
        const contentDisposition = response.headers.get('Content-Disposition');
        let filename = 'backtest.json';
        if (contentDisposition) {
            const matches = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/.exec(contentDisposition);
            if (matches && matches[1]) {
                filename = matches[1].replace(/['"]/g, '');
            }
        }

        a.download = filename;
        document.body.appendChild(a);
        a.click();

        // Cleanup
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);

        // Reset button
        downloadBtn.disabled = false;
        downloadBtn.textContent = '✅ Downloaded';

        // Reset button text after 2 seconds
        setTimeout(() => {
            downloadBtn.textContent = '⬇️ Download Backtest JSON';
        }, 2000);

    } catch (error) {
        console.error('Download error:', error);
        alert(`Download failed: ${error.message}`);

        // Reset button
        downloadBtn.disabled = false;
        downloadBtn.textContent = '⬇️ Download Backtest JSON';
    }
}

/**
 * Download archived strategy file
 */
async function downloadStrategyFile() {
    const resultId = document.getElementById('resultId').value;
    const downloadBtn = document.getElementById('downloadStrategyBtn');

    // Disable button and show loading state
    downloadBtn.disabled = true;
    downloadBtn.textContent = '⏳ Downloading...';

    try {
        const response = await fetch(`/api/result/${resultId}/strategy-file`);

        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || 'Download failed');
        }

        // Get the blob from response
        const blob = await response.blob();

        // Create download link
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;

        // Get filename from Content-Disposition header or use default
        const contentDisposition = response.headers.get('Content-Disposition');
        let filename = 'strategy.py';
        if (contentDisposition) {
            const matches = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/.exec(contentDisposition);
            if (matches && matches[1]) {
                filename = matches[1].replace(/['"]/g, '');
            }
        }

        a.download = filename;
        document.body.appendChild(a);
        a.click();

        // Cleanup
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);

        // Reset button
        downloadBtn.disabled = false;
        downloadBtn.textContent = '✅ Downloaded';

        // Reset button text after 2 seconds
        setTimeout(() => {
            downloadBtn.textContent = '⬇️ Download Strategy File';
        }, 2000);

    } catch (error) {
        console.error('Download error:', error);
        alert(`Download failed: ${error.message}`);

        // Reset button
        downloadBtn.disabled = false;
        downloadBtn.textContent = '⬇️ Download Strategy File';
    }
}

/**
 * Send backtest result to Discord
 */
async function sendToDiscord() {
    const resultId = document.getElementById('resultId').value;
    const discordBtn = document.getElementById('discordBtn');

    // Confirm action
    if (!confirm('Send strategy name, timeframe, dates, scores and trade metrics to the configured Discord webhook?')) {
        return;
    }

    // Disable button and show loading state
    discordBtn.disabled = true;
    discordBtn.textContent = '⏳ Sending...';

    try {
        const response = await fetch(`/api/result/${resultId}/send-discord`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            }
        });

        const result = await response.json();

        if (result.success) {
            // Success state
            discordBtn.textContent = '✅ Sent!';
            alert(result.message || 'Successfully sent to Discord!');

            // Reset button text after 2 seconds
            setTimeout(() => {
                discordBtn.disabled = false;
                discordBtn.textContent = '💬 Send to Discord';
            }, 2000);
        } else {
            throw new Error(result.error || 'Failed to send to Discord');
        }

    } catch (error) {
        console.error('Discord send error:', error);
        alert(`Failed to send to Discord: ${error.message}`);

        // Reset button
        discordBtn.disabled = false;
        discordBtn.textContent = '💬 Send to Discord';
    }
}

async function loadReportData(id) {
    try {
        const [response, chartResponse] = await Promise.all([
            fetch(`/api/result/${id}/json?selected=1`),
            fetch(`/api/result/${id}/equity-curve`)
        ]);

        if (response.status === 404) {
            throw new Error('Backtest JSON file not found. The file might have been deleted or moved.');
        }

        if (!response.ok) throw new Error('Failed to load backtest data');
        if (!chartResponse.ok) throw new Error('Failed to load authoritative chart data');

        const data = await response.json();
        const chartData = await chartResponse.json();

        if (!data?.strategy || data.strategy_name !== document.getElementById("resultId").dataset.strategy) {
            throw new Error('Invalid JSON format: Missing strategy data');
        }

        processAndRender(data, chartData);
    } catch (error) {
        console.error('Error:', error);
        const kpiGrid = document.getElementById('kpiGrid');
        kpiGrid.replaceChildren();
        const errorContainer = appendTextElement(kpiGrid, 'div', '', 'error-container');
        errorContainer.style.gridColumn = '1/-1';
        errorContainer.style.textAlign = 'center';
        errorContainer.style.padding = '2rem';
        const heading = appendTextElement(errorContainer, 'h3', 'Error Loading Report');
        heading.style.color = 'var(--danger-color)';
        appendTextElement(errorContainer, 'p', error.message);
        appendTextElement(
            errorContainer, 'p',
            'Please check whether the archived backtest JSON file still exists.'
        );
        // Hide charts and tables
        document.querySelector('.charts-section').style.display = 'none';
        document.querySelector('.tables-section').style.display = 'none';
    }
}

async function loadValidationData(id) {
    const container = document.getElementById('validationSection');
    if (!container) return;

    try {
        const response = await fetch(`/api/result/${id}/validation`);
        if (!response.ok) {
            let msg = 'Failed to load validation diagnostics';
            try {
                const err = await response.json();
                msg = err.error || msg;
            } catch (e) {
                // ignore parse errors
            }
            throw new Error(msg);
        }
        const data = await response.json();

        // Store validation data globally
        window.currentValidationData = data;

        renderValidation(data);

        // Blog post is now AI-generated (removed old template-based generation)
    } catch (error) {
        console.error('Validation error:', error);
        container.replaceChildren();
        const flags = appendTextElement(container, 'div', '', 'validation-flags');
        appendTextElement(flags, 'span', `Validation unavailable: ${error.message}`, 'flag-pill');
    }
}

async function loadActivityData(id, useControls = false) {
    const status = document.getElementById('activityStatus');
    if (!status) return;
    status.textContent = 'Loading activity analysis and local market context...';
    const params = new URLSearchParams();
    if (useControls || window.currentActivityData) {
        params.set('pair', document.getElementById('activityPair').value);
        params.set('direction', document.getElementById('activityDirection').value);
        params.set('outcome', document.getElementById('activityOutcome').value);
        params.set('mode', document.getElementById('activityMode').value);
        const days = document.getElementById('activityWindowDays').value;
        if (days) params.set('window_days', days);
    }
    params.set('market_context', document.getElementById('activityMarketContext').checked ? 'true' : 'false');
    try {
        const response = await fetch(`/api/result/${id}/activity-periods?${params.toString()}`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Activity analysis failed');
        window.currentActivityData = data;
        populateActivityControls(data);
        renderActivityAnalysis(data);
    } catch (error) {
        status.textContent = `Activity analysis unavailable: ${error.message}`;
        status.classList.add('error-container');
    }
}

function populateActivityControls(data) {
    const pairSelect = document.getElementById('activityPair');
    const selectedPair = data.filters?.pair || pairSelect.value || 'all';
    const existingPairs = new Set(Array.from(pairSelect.options).map(option => option.value));
    (data.available_pairs || []).forEach(pair => {
        if (existingPairs.has(pair)) return;
        const option = document.createElement('option');
        option.value = pair;
        option.textContent = pair;
        pairSelect.appendChild(option);
    });
    pairSelect.value = selectedPair;

    const windowSelect = document.getElementById('activityWindowDays');
    const selectedDays = String(data.window?.days || '');
    const choices = new Set(data.window?.choices || []);
    if (data.window?.days) choices.add(data.window.days);
    windowSelect.replaceChildren();
    Array.from(choices).sort((a, b) => a - b).forEach(days => {
        const option = document.createElement('option');
        option.value = String(days);
        option.textContent = `${days} days${days === data.window?.default_days ? ' (recommended)' : ''}`;
        windowSelect.appendChild(option);
    });
    windowSelect.value = selectedDays;
}

function renderActivityAnalysis(data) {
    const status = document.getElementById('activityStatus');
    status.classList.remove('error-container');
    status.replaceChildren();
    const title = document.createElement('strong');
    title.textContent = data.status === 'complete' ? 'Statistically eligible descriptive analysis' :
        data.status === 'descriptive_only' ? 'Descriptive analysis with limited sample' : 'No activity data';
    status.appendChild(title);
    if (data.thresholds) {
        const method = document.createElement('p');
        method.textContent = `${data.thresholds.explanation} Quiet: at most ${data.thresholds.quiet_max_trades} trades; busy: at least ${data.thresholds.busy_min_trades} trades. Minimum: ${data.thresholds.minimum_windows} windows and ${data.thresholds.minimum_filtered_trades} filtered trades.`;
        status.appendChild(method);
    }
    const source = document.createElement('p');
    source.textContent = data.market_context?.status === 'complete'
        ? `Market context: ${data.market_context.source}. ${data.market_context.method}`
        : 'Market context is unavailable or was not requested; activity calculations are still complete from Freqtrade trades.';
    status.appendChild(source);
    (data.warnings || []).forEach(warning => {
        const line = document.createElement('p');
        line.className = 'activity-warning';
        line.textContent = warning;
        status.appendChild(line);
    });

    renderActivitySummary(data);
    renderActivityTimeline(data);
    renderActivityTable(data);
}

function renderActivitySummary(data) {
    const container = document.getElementById('activitySummary');
    container.replaceChildren();
    const counts = data.summary?.classification_counts || {};
    const items = [
        ['Filtered trades', data.summary?.trade_count || 0, 'normal'],
        ['Busy profitable', counts.busy_profitable || 0, 'busy-profitable'],
        ['Busy unprofitable', counts.busy_unprofitable || 0, 'busy-unprofitable'],
        ['Quiet periods', counts.quiet || 0, 'quiet'],
        ['Normal periods', counts.normal || 0, 'normal'],
    ];
    items.forEach(([label, value, cssClass]) => {
        const card = document.createElement('div');
        card.className = `activity-summary-card ${cssClass}`;
        const number = document.createElement('strong');
        number.textContent = value;
        const text = document.createElement('span');
        text.textContent = label;
        card.append(number, text);
        container.appendChild(card);
    });
}

function renderActivityTimeline(data) {
    const dom = document.getElementById('activityTimelineChart');
    if (!dom) return;
    if (!data.periods?.length) {
        dom.textContent = 'No timeline is available for this result.';
        return;
    }
    const theme = getChartTheme();
    const colors = {
        busy_profitable: '#16a34a', busy_unprofitable: '#dc2626',
        quiet: '#2563eb', normal: '#94a3b8', no_data: '#d1d5db'
    };
    const labels = data.periods.map(period => period.start.slice(0, 10));
    const option = {
        tooltip: {
            trigger: 'axis',
            formatter: params => {
                const index = params[0]?.dataIndex ?? 0;
                const period = data.periods[index];
                const context = period.market_context || {};
                const expectancy = period.expectancy_ratio == null ? 'N/A' : `${(period.expectancy_ratio * 100).toFixed(3)}%`;
                const market = ['available', 'partial'].includes(context.status)
                    ? `${context.trend_regime}, ${context.volatility_regime} volatility, return ${context.market_return_pct.toFixed(2)}%${context.status === 'partial' ? ' (partial candles)' : ''}`
                    : 'No OHLCV context';
                return `<strong>${period.start.slice(0, 10)} – ${period.end.slice(0, 10)}</strong><br>` +
                    `Class: ${activityClassLabel(period.classification)}<br>Trades: ${period.trade_count}<br>` +
                    `Expectancy: ${expectancy}<br>Market: ${market}`;
            }
        },
        legend: { data: ['Trades', 'Expectancy %'], textStyle: theme.legendTextStyle },
        grid: getZoomGrid(75),
        xAxis: { type: 'category', data: labels, axisLabel: theme.axisLabel },
        yAxis: [
            { type: 'value', name: 'Trades', minInterval: 1, axisLabel: theme.axisLabel, splitLine: theme.splitLine },
            { type: 'value', name: 'Expectancy %', axisLabel: { ...theme.axisLabel, formatter: '{value}%' }, splitLine: { show: false } }
        ],
        dataZoom: getDataZoom(30),
        series: [
            {
                name: 'Trades', type: 'bar',
                data: data.periods.map(period => ({ value: period.trade_count, itemStyle: { color: colors[period.classification] } }))
            },
            {
                name: 'Expectancy %', type: 'line', yAxisIndex: 1, showSymbol: false,
                connectNulls: false, lineStyle: { color: '#f59e0b', width: 2 },
                data: data.periods.map(period => period.expectancy_ratio == null ? null : period.expectancy_ratio * 100)
            }
        ]
    };
    initChart(dom, option);
}

function activityClassLabel(value) {
    return ({
        busy_profitable: 'Busy · profitable', busy_unprofitable: 'Busy · unprofitable',
        quiet: 'Quiet', normal: 'Normal', no_data: 'No data'
    })[value] || value;
}

function renderActivityTable(data) {
    const body = document.querySelector('#activityTable tbody');
    body.replaceChildren();
    (data.periods || []).forEach(period => {
        const row = document.createElement('tr');
        const context = period.market_context || {};
        const values = [
            `${period.start.slice(0, 10)} – ${period.end.slice(0, 10)}`,
            activityClassLabel(period.classification),
            String(period.trade_count),
            period.win_rate == null ? 'N/A' : `${(period.win_rate * 100).toFixed(1)}%`,
            `${stakeMoney(period.total_profit_abs, data.stake_currency)} · ${(period.total_profit_ratio * 100).toFixed(2)}% sum`,
            period.expectancy_ratio == null ? 'N/A' : `${(period.expectancy_ratio * 100).toFixed(3)}% / trade`,
            ['available', 'partial'].includes(context.status)
                ? `${context.trend_regime} · ${context.volatility_regime} vol · ${context.market_return_pct.toFixed(2)}%${context.status === 'partial' ? ' · partial' : ''}`
                : 'No OHLCV data'
        ];
        values.forEach((value, index) => {
            const cell = document.createElement('td');
            cell.textContent = value;
            if (index === 1) cell.className = `activity-class ${period.classification}`;
            row.appendChild(cell);
        });
        body.appendChild(row);
    });
}

function renderValidation(data) {
    const container = document.getElementById('validationSection');
    if (!container) return;

    const fmtPct = (val, digits = 1) => {
        if (val === null || val === undefined || isNaN(val)) return 'N/A';
        return `${(val * 100).toFixed(digits)}%`;
    };
    const fmtNum = (val, digits = 2) => {
        if (val === null || val === undefined || isNaN(val)) return 'N/A';
        return Number(val).toFixed(digits);
    };
    const appendComponentVerdict = (heading, component) => {
        const available = component.status === 'complete';
        const state = !available ? 'unavailable' : (component.pass ? 'pass' : 'fail');
        appendTextElement(
            heading, 'span', !available ? 'Unavailable' : (component.pass ? 'Pass' : 'Fail'),
            `validation-test-state ${state}`
        );
    };
    const appendMetric = (card, label, value) => {
        const row = appendTextElement(card, 'div', '', 'validation-metric');
        appendTextElement(row, 'span', label);
        appendTextElement(row, 'span', value, 'value');
    };
    const appendCard = (grid, title, component, metrics, thinText = '') => {
        const card = appendTextElement(grid, 'div', '', 'validation-card');
        const heading = appendTextElement(card, 'h4', `${title} `);
        appendComponentVerdict(heading, component);
        metrics.forEach(([label, value]) => appendMetric(card, label, value));
        if (thinText) appendTextElement(card, 'small', thinText, 'text-secondary');
    };

    if (data.schema_version !== 'stratscorer.validation.v2') {
        throw new Error(`Unsupported validation schema: ${data.schema_version || 'missing'}`);
    }
    const ts = data.time_slicing || {};
    const mc = data.monte_carlo || {};
    const rw = data.rolling_underwater || {};
    const labels = {
        frac_profitable: 'Profitable share', profit_share_max: 'Largest share of positive profit',
        max_drawdown: 'Maximum slice drawdown', dd_mc_95: 'Drawdown p95',
        dd_mc_99: 'Drawdown p99', ls_mc_95: 'Losing streak p95',
        max_consec_neg: 'Consecutive non-positive windows',
        uw_max_duration_months: 'Longest underwater episode', uw_time_fraction: 'Time underwater',
        usable_returns: 'Usable returns', max_trades_in_slice: 'Most trades in a slice',
        max_trades_in_window: 'Most trades in a window'
    };
    const components = [['Time-Slicing', ts], ['Monte Carlo', mc], ['Rolling & Underwater', rw]];
    const appendChecks = () => {
        for (const [title, component] of components) {
            const checks = Object.values(component.checks || {});
            if (!checks.length) continue;
            const details = appendTextElement(container, 'details', '');
            details.open = component.pass !== true;
            appendTextElement(details, 'summary', `${title} — decision criteria`);
            for (const check of checks) {
                const format = value => check.unit === 'fraction' ? fmtPct(value, 3) : fmtNum(value, 2);
                const unit = check.unit === 'fraction' ? '' : ` ${check.unit}`;
                const verdict = check.pass == null ? 'Unavailable' : check.pass ? 'Pass' : 'Fail';
                const relation = {'<=': '≤', '>=': '≥'}[check.operator] || check.operator;
                const measured = check.metric === 'profit_share_max' && !ts.slices?.some(s => !s.thin && s.profit_abs > 0)
                    ? 'no positive slices' : format(check.value) + unit;
                const text = `${verdict} · ${labels[check.metric] || check.metric} · ${measured} · required ${relation} ${format(check.threshold)}${unit}`;
                appendTextElement(details, 'div', text, check.pass === false ? 'text-red' : '');
            }
        }
        for (const warning of data.warnings || []) appendTextElement(container, 'p', warning);
    };
    const thinSlices = (ts.slices || []).filter(s => s.thin).length;
    const thinWindows = (rw.windows || []).filter(w => w.thin).length;
    container.replaceChildren();

    const header = appendTextElement(container, 'div', '', 'validation-header');

    if (data.status !== 'complete') {
        appendTextElement(header, 'div', '⚠️ Unavailable', 'validation-badge fail');
        appendTextElement(header, 'div', data.method_version, 'text-secondary');
        appendTextElement(container, 'p', 'At least one component lacks sufficient evidence. No overall verdict is available.');
        appendChecks();
        renderValidationCharts({ ts, mc, rw });
        return;
    }

    const validationComponents = [ts, mc, rw];
    const passedTestCount = validationComponents.filter(component => component.pass === true).length;
    const totalTestCount = validationComponents.length;
    const overallLabel = data.overall_pass
        ? `✅ Overall pass — ${passedTestCount} of ${totalTestCount} tests passed`
        : `⛔ Overall fail — ${passedTestCount} of ${totalTestCount} tests passed`;
    appendTextElement(
        header, 'div', overallLabel,
        `validation-badge ${data.overall_pass ? 'pass' : 'fail'}`
    );
    appendTextElement(
        header, 'div', `${data.schema_version} · ${data.method_version} · realized daily portfolio returns`,
        'text-secondary'
    );
    const grid = appendTextElement(container, 'div', '', 'validation-grid');
    appendCard(grid, 'Time-Slicing', ts, [
        ['Slices assessed', ts.sample_size?.slices ?? 'N/A'],
        ['Profitable slices', `${fmtNum(ts.frac_profitable ? ts.frac_profitable * 100 : 0, 1)}%`],
        ['Max profit share', ts.slices?.some(s => !s.thin && s.profit_abs > 0) ? fmtPct(ts.profit_share_max) : 'No positive slices'],
        ['Median slice DD', fmtPct(ts.dd_median_abs || 0)],
    ], thinSlices ? `${thinSlices} thin slice${thinSlices > 1 ? 's' : ''} (skipped)` : '');
    appendCard(grid, 'Monte Carlo', mc, [
        ['Observed daily DD', fmtPct(mc.dd_hist_abs)],
        ['DD p95', fmtPct(mc.dd_mc_95 || 0)],
        ['DD p99', fmtPct(mc.dd_mc_99 || 0)],
        ['Losing streak p95', mc.ls_mc_95 !== undefined ? mc.ls_mc_95 : 'N/A'],
        ['Blocks / Paths', `${mc.block_len || '–'} / ${mc.n_paths || '–'}`],
    ]);
    appendCard(grid, 'Rolling & Underwater', rw, [
        ['Windows assessed', rw.sample_size?.windows ?? 'N/A'],
        ['Profitable windows', `${fmtNum(rw.frac_profitable ? rw.frac_profitable * 100 : 0, 1)}%`],
        ['Max non-positive windows', rw.max_consec_neg !== undefined ? rw.max_consec_neg : 'N/A'],
        ['Longest underwater', `${fmtNum(rw.uw_max_duration_months || 0, 1)} mo`],
        ['Time underwater', fmtPct(rw.uw_time_fraction || 0)],
    ], thinWindows ? `${thinWindows} thin window${thinWindows > 1 ? 's' : ''} (skipped)` : '');
    appendChecks();
    renderValidationCharts({ ts, mc, rw });
}

function renderValidationCharts({ ts, mc, rw }) {
    const theme = getChartTheme();

    const showUnavailable = (dom, message) => {
        if (!dom) return;
        if (chartInstances[dom.id]) {
            chartInstances[dom.id].dispose();
            delete chartInstances[dom.id];
        }
        dom.replaceChildren();
        appendTextElement(dom, 'div', message, 'chart-empty-state');
    };
    const cumulativePercentages = counts => {
        const total = counts.reduce((sum, count) => sum + count, 0);
        let cumulative = 0;
        return counts.map(count => {
            cumulative += count;
            return total ? cumulative / total * 100 : 0;
        });
    };
    const nearestCategory = (values, labels, target) => {
        if (!values.length) return undefined;
        let nearest = 0;
        for (let index = 1; index < values.length; index++) {
            if (Math.abs(values[index] - target) < Math.abs(values[nearest] - target)) nearest = index;
        }
        return labels[nearest];
    };

    // Time-slicing chart: bars for profit, line for dd
    const sliceChartDom = document.getElementById('robustSliceChart');
    if (sliceChartDom && Array.isArray(ts.slices)) {
        const validSlices = ts.slices.filter(s => !s.thin);
        if (!validSlices.length) {
            showUnavailable(sliceChartDom, 'Not enough non-thin half-year slices to plot.');
        } else {
            const categories = validSlices.map(s => s.start.slice(0, 10));
            const profits = validSlices.map(s => s.profit_abs || 0);
            const dds = validSlices.map(s => (s.dd_abs || 0) * 100);

            const sliceOption = {
                tooltip: { trigger: 'axis' },
                legend: { data: ['Profit', 'Slice DD %'], textStyle: { color: theme.textColor } },
                grid: { left: '8%', right: '4%', top: '10%', bottom: 80, containLabel: true },
                xAxis: { type: 'category', data: categories, axisLabel: theme.axisLabel },
                yAxis: [
                    { type: 'value', name: 'Profit', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
                    { type: 'value', name: 'DD %', axisLabel: theme.axisLabel, splitLine: theme.splitLine }
                ],
                series: [
                    { name: 'Profit', type: 'bar', data: profits, itemStyle: { color: '#22c55e' } },
                    { name: 'Slice DD %', type: 'line', yAxisIndex: 1, data: dds, smooth: true, itemStyle: { color: '#ef4444' } }
                ],
                dataZoom: [
                    { type: 'slider', start: 0, end: 100, height: 18, bottom: 30 },
                    { type: 'inside' }
                ]
            };
            initChart(sliceChartDom, sliceOption);
        }
    } else {
        showUnavailable(sliceChartDom, 'Time-slicing data is unavailable.');
    }

    // Monte Carlo equity percentile paths are transported directly in compact form.
    const mcEquityDom = document.getElementById('robustMcEquityChart');
    const percentiles = mc.equity_percentiles || {};
    const steps = percentiles.steps || [];
    if (mcEquityDom && steps.length) {
        initChart(mcEquityDom, {
            tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
            legend: { data: ['5th Percentile', 'Median', '95th Percentile'], textStyle: { color: theme.textColor } },
            grid: { left: '8%', right: '4%', top: '15%', bottom: 70, containLabel: true },
            xAxis: { type: 'category', data: steps, name: 'Daily Portfolio Observation', axisLabel: theme.axisLabel },
            yAxis: { type: 'value', name: 'Equity Multiplier', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
            series: [
                { name: '5th Percentile', type: 'line', data: percentiles.p05 || [], showSymbol: false, lineStyle: { color: '#ef4444', type: 'dashed', width: 2 } },
                { name: 'Median', type: 'line', data: percentiles.p50 || [], showSymbol: false, lineStyle: { color: '#f59e0b', width: 2 } },
                { name: '95th Percentile', type: 'line', data: percentiles.p95 || [], showSymbol: false, lineStyle: { color: '#22c55e', type: 'dashed', width: 2 } }
            ],
            dataZoom: getDataZoom(20)
        });
    } else {
        showUnavailable(mcEquityDom, 'Monte Carlo equity percentiles are unavailable.');
    }

    // Monte Carlo drawdown distribution uses the compact server histogram.
    const mcDdHistDom = document.getElementById('robustMcDdHistChart');
    const ddHistogram = mc.dd_histogram || {};
    const ddCounts = ddHistogram.counts || [];
    if (mcDdHistDom && ddCounts.length) {
        const ddCenters = ddHistogram.centers || [];
        const ddLabels = ddCenters.map(value => (value * 100).toFixed(1));
        const cumulativePct = cumulativePercentages(ddCounts);
        const observedDD = (mc.dd_hist_abs || 0) * 100;
        initChart(mcDdHistDom, {
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
            legend: { data: ['Frequency', 'Cumulative %'], textStyle: { color: theme.textColor } },
            grid: { left: '8%', right: '8%', top: '15%', bottom: 70, containLabel: true },
            xAxis: { type: 'category', data: ddLabels, name: 'Drawdown %', axisLabel: { ...theme.axisLabel, rotate: 45 } },
            yAxis: [
                { type: 'value', name: 'Frequency', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
                { type: 'value', name: 'Cumulative %', max: 100, axisLabel: theme.axisLabel, splitLine: { show: false } }
            ],
            series: [
                { name: 'Frequency', type: 'bar', data: ddCounts, itemStyle: { color: '#22c55e', opacity: 0.7 },
                    markLine: {
                        silent: true,
                        lineStyle: { color: '#ef4444', width: 2, type: 'dashed' },
                        data: [{ xAxis: nearestCategory(ddCenters, ddLabels, mc.dd_hist_abs || 0), label: { formatter: `Realized\n${observedDD.toFixed(1)}%` } }]
                    }
                },
                { name: 'Cumulative %', type: 'line', yAxisIndex: 1, data: cumulativePct, smooth: true, lineStyle: { color: '#3b82f6', width: 2 } }
            ],
            dataZoom: getDataZoom(20)
        });
    } else {
        showUnavailable(mcDdHistDom, 'Monte Carlo drawdown distribution is unavailable.');
    }

    // Losing streaks are already binned on the server; never rebuild an array
    // from floating-point bin centers (the old code caused RangeError here).
    const mcLsHistDom = document.getElementById('robustMcLsHistChart');
    const lsHistogram = mc.ls_histogram || {};
    const lsCounts = lsHistogram.counts || [];
    if (mcLsHistDom && lsCounts.length) {
        const lsCenters = lsHistogram.centers || [];
        const lsLabels = lsCenters.map(value => String(value));
        initChart(mcLsHistDom, {
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
            legend: { data: ['Frequency', 'Cumulative %'], textStyle: { color: theme.textColor } },
            grid: { left: '8%', right: '8%', top: '15%', bottom: 70, containLabel: true },
            xAxis: { type: 'category', data: lsLabels, name: 'Consecutive Losing Daily Observations', axisLabel: theme.axisLabel },
            yAxis: [
                { type: 'value', name: 'Frequency', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
                { type: 'value', name: 'Cumulative %', max: 100, axisLabel: theme.axisLabel, splitLine: { show: false } }
            ],
            series: [
                { name: 'Frequency', type: 'bar', data: lsCounts, itemStyle: { color: '#f97316', opacity: 0.7 },
                    markLine: {
                        silent: true,
                        lineStyle: { color: '#ef4444', width: 2, type: 'dashed' },
                        data: [{ xAxis: nearestCategory(lsCenters, lsLabels, mc.ls_mc_95 || 0), label: { formatter: `p95: ${mc.ls_mc_95 || 0}` } }]
                    }
                },
                { name: 'Cumulative %', type: 'line', yAxisIndex: 1, data: cumulativePercentages(lsCounts), smooth: true, lineStyle: { color: '#3b82f6', width: 2 } }
            ],
            dataZoom: getDataZoom(20)
        });
    } else {
        showUnavailable(mcLsHistDom, 'Monte Carlo losing-streak distribution is unavailable.');
    }

    // Compact summary with a shared category axis and separate units.
    const mcChartDom = document.getElementById('robustMcChart');
    if (mcChartDom && mc.status === 'complete') {
        const categories = ['Realized DD', 'MC p95 DD', 'MC p99 DD', 'MC p95 losing streak'];
        initChart(mcChartDom, {
            tooltip: { trigger: 'axis' },
            legend: { data: ['Drawdown %', 'Losing daily observations'], textStyle: { color: theme.textColor } },
            grid: { left: '8%', right: '4%', top: '10%', bottom: 60, containLabel: true },
            xAxis: { type: 'category', data: categories, axisLabel: theme.axisLabel },
            yAxis: [
                { type: 'value', name: 'Drawdown %', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
                { type: 'value', name: 'Losing observations', axisLabel: theme.axisLabel, splitLine: { show: false } }
            ],
            series: [
                { name: 'Drawdown %', type: 'bar', data: [(mc.dd_hist_abs || 0) * 100, (mc.dd_mc_95 || 0) * 100, (mc.dd_mc_99 || 0) * 100, null], itemStyle: { color: '#ef4444' } },
                { name: 'Losing daily observations', type: 'bar', yAxisIndex: 1, data: [null, null, null, mc.ls_mc_95 || 0], itemStyle: { color: '#f97316' } }
            ]
        });
    } else {
        showUnavailable(mcChartDom, 'Monte Carlo summary is unavailable.');
    }

    // Rolling returns chart
    const rollingRetDom = document.getElementById('robustRollingReturnChart');
    if (rollingRetDom && Array.isArray(rw.windows)) {
        const validWindows = rw.windows.filter(w => !w.thin);
        if (!validWindows.length) {
            showUnavailable(rollingRetDom, 'Not enough non-thin six-month windows to plot.');
        } else {
            const x = validWindows.map(w => w.start.slice(0, 10));
            const returns = validWindows.map(w => (w.ret || 0) * 100);
            const rollOption = {
                tooltip: { trigger: 'axis' },
                grid: { left: '8%', right: '4%', top: '10%', bottom: 70, containLabel: true },
                xAxis: { type: 'category', data: x, axisLabel: theme.axisLabel },
                yAxis: { type: 'value', name: 'Return %', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
                series: [{
                    name: '6M Return %',
                    type: 'line',
                    data: returns,
                    smooth: true,
                    itemStyle: { color: '#22c55e' },
                    areaStyle: { opacity: 0.15 }
                }],
                dataZoom: getDataZoom(20)
            };
            initChart(rollingRetDom, rollOption);
        }
    } else {
        showUnavailable(rollingRetDom, 'Rolling return data is unavailable.');
    }

    // Rolling drawdown chart
    const rollingDdDom = document.getElementById('robustRollingDdChart');
    if (rollingDdDom && Array.isArray(rw.windows)) {
        const validWindows = rw.windows.filter(w => !w.thin);
        if (!validWindows.length) {
            showUnavailable(rollingDdDom, 'Not enough non-thin six-month windows to plot.');
        } else {
            const x = validWindows.map(w => w.start.slice(0, 10));
            const dds = validWindows.map(w => (w.dd_abs || 0) * 100);
            const rollDdOption = {
                tooltip: { trigger: 'axis' },
                grid: { left: '8%', right: '4%', top: '10%', bottom: 70, containLabel: true },
                xAxis: { type: 'category', data: x, axisLabel: theme.axisLabel },
                yAxis: { type: 'value', name: 'DD %', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
                series: [{
                    name: '6M Max DD %',
                    type: 'line',
                    data: dds,
                    smooth: true,
                    itemStyle: { color: '#ef4444' },
                    areaStyle: { opacity: 0.15 }
                }],
                dataZoom: getDataZoom(20)
            };
            initChart(rollingDdDom, rollDdOption);
        }
    } else {
        showUnavailable(rollingDdDom, 'Rolling drawdown data is unavailable.');
    }
}

function processAndRender(data, chartData) {
    const { strategy: strategyData, comparison: comparisonData } = data;

    // Store data globally for blog post generation
    window.currentStrategyData = strategyData;
    window.currentComparisonData = comparisonData;

    // 2. Render KPIs
    window.currentRatioNotes = data.ratio_notes || {};
    renderKPIs(strategyData, comparisonData, window.currentRatioNotes);

    // 3.5 Render Performance Metrics Dashboard
    renderPerformanceMetrics(data, chartData);

    // 3.7 Blog Post is now AI-generated, not template-based
    // (removed old renderBlogPost call - blog is now part of AI Analysis tab)

    // 4. Calculations
    const trades = strategyData.trades || [];
    renderChartMethodology(chartData);

    // 5. Render Charts with Lazy Loading
    renderEquityChart(chartData.equity_curve || [], trades);
    renderDrawdownChart(chartData.drawdown || { curve: [], statistics: {} });

    // Lazy load additional charts
    lazyLoadChart('monthlyChart', () => renderMonthlyChart(chartData.monthly_returns || []));
    lazyLoadChart('distributionChart', () => renderDistributionChart(trades));
    lazyLoadChart('durationChart', () => renderDurationChart(trades));
    lazyLoadChart('entryPieChart', () => renderEntryExitPieCharts(trades));
    lazyLoadChart('entryExitStackedChart', () => renderEntryExitStackedBarChart(trades));
    lazyLoadChart('entryProfitabilityChart', () => renderSignalProfitabilityCharts(trades));
    lazyLoadChart('pairComparisonChart', () => renderPairComparisonChart(trades));

    // 5. Render Tables
    renderTradesTable(trades);
    renderPairsTable(trades, strategyData.stake_currency);
}

function renderChartMethodology(chartData) {
    const container = document.getElementById('chartMethodology');
    if (!container) return;
    if (!chartData || chartData.schema_version !== 'stratscorer.chart.v2') {
        throw new Error('Unsupported or missing chart-data schema');
    }
    const engine = chartData.engine_drawdown || {};
    const engineText = engine.value === null || engine.value === undefined
        ? 'Engine drawdown unavailable'
        : `Stored Freqtrade drawdown: ${(engine.value * 100).toFixed(2)}%`;
    container.replaceChildren();
    appendTextElement(container, 'strong', chartData.methodology.label);
    appendTextElement(container, 'span', ` · ${chartData.schema_version} · ${engineText}`);
    appendTextElement(
        container, 'p',
        'Charts use absolute portfolio P&L and the Freqtrade starting balance; they do not compound individual trade returns.'
    );
    const metrics = chartData.drawdown_metrics;
    if (metrics) {
        appendTextElement(container, 'p', 'Realized drawdowns in UTC. Open-position risk is unavailable.');
        for (const [label, value] of [
            ['Largest closed-trade loss from peak', metrics.trade_absolute],
            ['Largest closed-trade percentage decline', metrics.trade_relative],
            ['Largest daily percentage decline', metrics.daily_relative],
        ]) {
            if (value) appendTextElement(container, 'p',
                `${label} · ${stakeMoney(value.amount, metrics.currency)} (${value.pct.toFixed(2)}%) · ` +
                `${value.peak.toFixed(2)} on ${value.peak_utc} → ${value.trough.toFixed(2)} on ${value.trough_utc}`);
        }
    }
    if (chartData.warnings?.length) {
        const list = appendTextElement(container, 'ul', '');
        chartData.warnings.forEach(warning => appendTextElement(list, 'li', warning));
    }
}

// Lazy loading helper
function lazyLoadChart(elementId, renderFn) {
    const element = document.getElementById(elementId);
    if (!element) return;

    const observer = new IntersectionObserver((entries) => {
        entries.forEach(entry => {
            if (entry.isIntersecting) {
                renderFn();
                observer.unobserve(element);
            }
        });
    }, { rootMargin: '100px' }); // Load 100px before visible

    observer.observe(element);
}

// Shared chart theme helpers to keep fonts/colors consistent
function getChartTheme() {
    const isDarkMode = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    const textColor = isDarkMode ? '#e5e7eb' : '#374151';
    const labelColor = isDarkMode ? '#d1d5db' : '#6b7280';
    const gridColor = isDarkMode ? 'rgba(148, 163, 184, 0.25)' : 'rgba(107, 114, 128, 0.25)';

    return {
        isDarkMode,
        textColor,
        labelColor,
        axisLabel: { color: labelColor, fontSize: 11 },
        nameTextStyle: { color: labelColor, fontSize: 11 },
        legendTextStyle: { color: textColor, fontSize: 11 },
        splitLine: { lineStyle: { color: gridColor, opacity: 0.4 } }
    };
}

// Shared zoom config so the slider bar has consistent height/spacing
function getDataZoom(bottom = 30) {
    return [
        { type: 'slider', start: 0, end: 100, height: 20, bottom },
        { type: 'inside' }
    ];
}

// Shared grid spacing for zoomed charts so the slider sits below x-axis labels
const DEFAULT_ZOOM_GRID_BOTTOM = 60; // px
function getZoomGrid(bottom = DEFAULT_ZOOM_GRID_BOTTOM) {
    return { left: '1%', right: '1%', bottom, top: '5%', containLabel: true };
}

// --- Rendering Logic ---

function renderKPIs(strat, comp, notes = {}) {
    const kpiContainer = document.getElementById('kpiGrid');

    // Helper to get value from comp or strat
    const getVal = (key) => {
        const val = strat[key] ?? comp?.[key];
        return val !== undefined && val !== null ? val : 'N/A';
    };

    // Helper to safely format numeric values
    const safeFixed = (value, decimals = 2) => {
        if (value === 'N/A' || value === null || value === undefined) return 'N/A';
        const num = parseFloat(value);
        return isNaN(num) ? 'N/A' : num.toFixed(decimals);
    };

    // Helper to determine color class based on thresholds
    const getColorClass = (value, thresholds) => {
        if (value === 'N/A' || value === null || value === undefined || isNaN(parseFloat(value))) return '';
        const numValue = parseFloat(value);
        if (numValue >= thresholds.excellent) return 'text-green';
        if (numValue >= thresholds.good) return 'text-yellow';
        if (numValue >= thresholds.mediocre) return 'text-orange';
        return 'text-red';
    };

    // Note: Different fields have different formats in Freqtrade JSON:
    // - profit_total_pct, profit_mean_pct: percentage points
    // - winrate, max_drawdown_account, cagr: In ratio format (0.197 = 19.7%)
    // - Other metrics: As-is

    // Requested order: Total Profit, Win Rate, Max Drawdown, Profit Factor, Total Trades, then all others
    const total = Number.isFinite(strat.profit_total) ? strat.profit_total * 100 : getVal('profit_total_pct');
    const metrics = [
        {
            label: 'Total Profit',
            value: Number.isFinite(total) ? safeFixed(total) + '%' : 'N/A',
            class: total > 0 ? 'text-green' : total < 0 ? 'text-red' : ''
        },
        {
            label: 'Win Rate',
            value: (getVal('winrate') !== 'N/A' ? safeFixed(getVal('winrate') * 100) : 'N/A') + '%',
            class: getColorClass(getVal('winrate'), { excellent: 0.60, good: 0.50, mediocre: 0.40 })
        },
        {
            label: 'Max Drawdown',
            value: (getVal('max_drawdown_account') !== 'N/A' ? safeFixed(getVal('max_drawdown_account') * 100) : 'N/A') + '%',
            // Drawdown is inverse - lower is better
            class: getColorClass(-getVal('max_drawdown_account'), { excellent: -0.10, good: -0.20, mediocre: -0.30 })
        },
        {
            label: 'Profit Factor',
            ratio: 'profit_factor',
            value: safeFixed(getVal('profit_factor')),
            class: getColorClass(getVal('profit_factor'), { excellent: 2.0, good: 1.75, mediocre: 1.5 })
        },
        {
            label: 'Total Trades',
            value: getVal('total_trades'),
            class: '' // Neutral - no color coding
        },
        {
            label: 'Sharpe Ratio',
            ratio: 'sharpe',
            value: safeFixed(getVal('sharpe')),
            class: getColorClass(getVal('sharpe'), { excellent: 3.0, good: 2.0, mediocre: 1.0 })
        },
        {
            label: 'Sortino Ratio',
            ratio: 'sortino',
            value: safeFixed(getVal('sortino')),
            class: getColorClass(getVal('sortino'), { excellent: 3.0, good: 2.0, mediocre: 1.0 })
        },
        {
            label: 'Calmar Ratio',
            ratio: 'calmar',
            value: safeFixed(getVal('calmar')),
            class: getColorClass(getVal('calmar'), { excellent: 3.0, good: 2.0, mediocre: 1.0 })
        },
        {
            label: 'Expectancy',
            value: safeFixed(getVal('expectancy')),
            class: getColorClass(getVal('expectancy'), { excellent: 0.50, good: 0.25, mediocre: 0.10 })
        },
        {
            label: 'Expectancy Ratio',
            ratio: 'expectancy_ratio',
            value: safeFixed(getVal('expectancy_ratio')),
            class: getColorClass(getVal('expectancy_ratio'), { excellent: 0.50, good: 0.25, mediocre: 0.10 })
        },
        {
            label: 'CAGR',
            value: (getVal('cagr') !== 'N/A' ? safeFixed(getVal('cagr') * 100) : 'N/A') + '%',
            class: getColorClass(getVal('cagr'), { excellent: 0.30, good: 0.20, mediocre: 0.10 })
        },
        {
            label: 'SQN',
            value: safeFixed(getVal('sqn')),
            class: getColorClass(getVal('sqn'), { excellent: 3.0, good: 2.0, mediocre: 1.6 })
        }
    ];

    kpiContainer.innerHTML = metrics.map(m => `
        <div class="kpi-card">
            <div class="kpi-label">${m.label}</div>
            <div class="kpi-value ${m.class || ''}">${m.value}</div>
        </div>
    `).join('');
    metrics.forEach(({ ratio }, index) => {
        if (!ratio || !notes[ratio]) return;
        const value = kpiContainer.children[index].querySelector('.kpi-value');
        value.className = 'kpi-value';
        StratScorerScore.unavailableRatio(value, ratio, notes[ratio]);
    });
}

function renderEquityChart(data, trades) {
    const chartDom = document.getElementById('equityChart');
    if (!chartDom) return;

    const theme = getChartTheme();

    const option = {
        tooltip: {
            trigger: 'axis',
            formatter: function (params) {
                let html = params[0].axisValueLabel + '<br/>';
                params.forEach(p => {
                    if (p.seriesName === 'Equity') {
                        html += `Equity: ${stakeMoney(p.value[1])}<br/>`;
                    }
                });
                return html;
            }
        },
        grid: getZoomGrid(),
        xAxis: { type: 'time', axisLabel: theme.axisLabel, nameTextStyle: theme.nameTextStyle },
        yAxis: { type: 'value', scale: true, axisLabel: theme.axisLabel, splitLine: theme.splitLine },
        series: [{
            name: 'Equity',
            type: 'line',
            data: data.map(d => [d.date, d.balance]),
            smooth: true,
            showSymbol: false,
            lineStyle: { width: 2, color: '#22c55e' },
            areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: 'rgba(34, 197, 94, 0.5)' }, { offset: 1, color: 'rgba(34, 197, 94, 0.0)' }]) },
            markPoint: {
                data: [
                    { type: 'max', name: 'Max' },
                    { type: 'min', name: 'Min' }
                ],
                label: {
                    formatter: function (param) {
                        return param.value.toFixed(2);
                    }
                }
            }
        }],
        dataZoom: getDataZoom(30)
    };
    initChart(chartDom, option);
}

function renderDrawdownChart(drawdownData) {
    const chartDom = document.getElementById('drawdownChart');
    if (!chartDom) return;

    const theme = getChartTheme();
    const { curve, statistics } = drawdownData;

    // Prepare markPoint data for top 3 drawdowns
    const markPointData = [];
    if (statistics.largest) {
        markPointData.push({
            name: 'Largest DD',
            coord: [statistics.largest.date, statistics.largest.drawdown],
            value: statistics.largest.drawdown.toFixed(2) + '%',
            itemStyle: { color: '#dc2626' }, // Red
            label: {
                formatter: '#1\n{c}%',
                fontSize: 10,
                fontWeight: 'bold'
            }
        });
    }
    if (statistics.secondLargest) {
        markPointData.push({
            name: '2nd Largest DD',
            coord: [statistics.secondLargest.date, statistics.secondLargest.drawdown],
            value: statistics.secondLargest.drawdown.toFixed(2) + '%',
            itemStyle: { color: '#f97316' }, // Orange
            label: {
                formatter: '#2\n{c}%',
                fontSize: 10,
                fontWeight: 'bold'
            }
        });
    }
    if (statistics.thirdLargest) {
        markPointData.push({
            name: '3rd Largest DD',
            coord: [statistics.thirdLargest.date, statistics.thirdLargest.drawdown],
            value: statistics.thirdLargest.drawdown.toFixed(2) + '%',
            itemStyle: { color: '#eab308' }, // Yellow
            label: {
                formatter: '#3\n{c}%',
                fontSize: 10,
                fontWeight: 'bold'
            }
        });
    }

    const option = {
        tooltip: {
            trigger: 'axis',
            formatter: (params) => {
                const point = params[0];
                const dateLabel = point.axisValueLabel;
                const drawdownVal = parseFloat(point.value[1]);
                return `${dateLabel}<br/>Drawdown: ${drawdownVal.toFixed(2)}%`;
            }
        },
        grid: getZoomGrid(),
        xAxis: { type: 'time', axisLabel: theme.axisLabel, nameTextStyle: theme.nameTextStyle },
        yAxis: { type: 'value', inverse: true, axisLabel: theme.axisLabel, splitLine: theme.splitLine }, // Drawdown goes down
        series: [{
            name: 'Drawdown',
            type: 'line',
            data: curve.map(d => [d.date, d.drawdown]),
            smooth: true,
            showSymbol: false,
            lineStyle: { width: 1, color: '#ef4444' },
            areaStyle: { color: '#ef4444', opacity: 0.2 },
            markPoint: {
                data: markPointData,
                symbolSize: 50,
                label: {
                    color: '#fff',
                    fontSize: 10
                }
            }
        }],
        dataZoom: getDataZoom(30)
    };
    initChart(chartDom, option);

    // Render statistics table below the chart
    renderDrawdownStatistics(statistics);
}

function renderDrawdownStatistics(statistics) {
    const container = document.getElementById('drawdownStatsTable');
    if (!container) return;

    // Format date helper
    const formatDate = (dateStr) => {
        if (!dateStr) return 'N/A';
        const date = new Date(dateStr);
        return date.toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });
    };

    // Create the statistics table HTML
    const tableHTML = `
        <div class="drawdown-stats-container">
            <div class="drawdown-stat-card">
                <div class="stat-header">Largest Drawdown</div>
                <div class="stat-value ${statistics.largest ? 'text-red' : ''}">${statistics.largest ? '-' + statistics.largest.drawdown.toFixed(2) + '%' : 'N/A'}</div>
                ${statistics.largest ? `
                    <div class="stat-details">
                        <div class="stat-detail-row">
                            <span class="label">Date:</span>
                            <span class="value">${formatDate(statistics.largest.date)}</span>
                        </div>
                        <div class="stat-detail-row">
                            <span class="label">Peak:</span>
                            <span class="value">${statistics.largest.peak.toFixed(2)}</span>
                        </div>
                        <div class="stat-detail-row">
                            <span class="label">Balance:</span>
                            <span class="value">${statistics.largest.balance.toFixed(2)}</span>
                        </div>
                    </div>
                ` : ''}
            </div>

            <div class="drawdown-stat-card">
                <div class="stat-header">Second Largest</div>
                <div class="stat-value ${statistics.secondLargest ? 'text-orange' : ''}">${statistics.secondLargest ? '-' + statistics.secondLargest.drawdown.toFixed(2) + '%' : 'N/A'}</div>
                ${statistics.secondLargest ? `
                    <div class="stat-details">
                        <div class="stat-detail-row">
                            <span class="label">Date:</span>
                            <span class="value">${formatDate(statistics.secondLargest.date)}</span>
                        </div>
                        <div class="stat-detail-row">
                            <span class="label">Peak:</span>
                            <span class="value">${statistics.secondLargest.peak.toFixed(2)}</span>
                        </div>
                        <div class="stat-detail-row">
                            <span class="label">Balance:</span>
                            <span class="value">${statistics.secondLargest.balance.toFixed(2)}</span>
                        </div>
                    </div>
                ` : ''}
            </div>

            <div class="drawdown-stat-card">
                <div class="stat-header">Third Largest</div>
                <div class="stat-value ${statistics.thirdLargest ? 'text-yellow' : ''}">${statistics.thirdLargest ? '-' + statistics.thirdLargest.drawdown.toFixed(2) + '%' : 'N/A'}</div>
                ${statistics.thirdLargest ? `
                    <div class="stat-details">
                        <div class="stat-detail-row">
                            <span class="label">Date:</span>
                            <span class="value">${formatDate(statistics.thirdLargest.date)}</span>
                        </div>
                        <div class="stat-detail-row">
                            <span class="label">Peak:</span>
                            <span class="value">${statistics.thirdLargest.peak.toFixed(2)}</span>
                        </div>
                        <div class="stat-detail-row">
                            <span class="label">Balance:</span>
                            <span class="value">${statistics.thirdLargest.balance.toFixed(2)}</span>
                        </div>
                    </div>
                ` : ''}
            </div>

            <div class="drawdown-stat-card">
                <div class="stat-header">Average Drawdown</div>
                <div class="stat-value">${statistics.average.toFixed(2)}%</div>
                <div class="stat-details">
                    <div class="stat-detail-row">
                        <span class="label">Over backtest</span>
                    </div>
                </div>
            </div>

            <div class="drawdown-stat-card">
                <div class="stat-header">DD from Highest Peak</div>
                <div class="stat-value text-red">${statistics.maxFromPeak.toFixed(2)}%</div>
                <div class="stat-details">
                    <div class="stat-detail-row">
                        <span class="label">Maximum observed</span>
                    </div>
                </div>
            </div>
        </div>
    `;

    container.innerHTML = tableHTML;
}

function renderMonthlyChart(data) {
    const chartDom = document.getElementById('monthlyChart');
    if (!chartDom) return;

    const theme = getChartTheme();

    const option = {
        tooltip: {
            trigger: 'axis',
            formatter: (params) => {
                const point = params[0];
                const profitVal = parseFloat(point.value);
                return `${point.axisValueLabel}<br/>Portfolio return: ${profitVal.toFixed(2)}%`;
            }
        },
        grid: { left: '1%', right: '1%', bottom: '8%', top: '5%', containLabel: true },
        xAxis: { type: 'category', data: data.map(d => d.month), axisLabel: theme.axisLabel, nameTextStyle: theme.nameTextStyle },
        yAxis: { type: 'value', axisLabel: theme.axisLabel, splitLine: theme.splitLine },
        series: [{
            name: 'Portfolio Return',
            type: 'bar',
            data: data.map(d => ({
                value: d.return_pct,
                itemStyle: { color: d.return_pct >= 0 ? '#22c55e' : '#ef4444' }
            }))
        }]
    };
    initChart(chartDom, option);
}

let currentTrades = [];
let currentPage = 1;
const itemsPerPage = 20;
let sortField = 'close_date';
let sortDirection = 'desc';

function renderTradesTable(trades) {
    currentTrades = trades;
    updateTradesTable();
}

function updateTradesTable() {
    // Sort
    const sorted = [...currentTrades].sort((a, b) => {
        let valA = a[sortField];
        let valB = b[sortField];

        if (sortField === 'open_date' || sortField === 'close_date') {
            valA = new Date(valA);
            valB = new Date(valB);
        }

        if (valA < valB) return sortDirection === 'asc' ? -1 : 1;
        if (valA > valB) return sortDirection === 'asc' ? 1 : -1;
        return 0;
    });

    // Paginate
    const totalPages = Math.ceil(sorted.length / itemsPerPage);
    const start = (currentPage - 1) * itemsPerPage;
    const paginated = sorted.slice(start, start + itemsPerPage);

    const tbody = document.getElementById('tradesBody');

    // Use DocumentFragment for better performance
    const fragment = document.createDocumentFragment();

    paginated.forEach((t, i) => {
        const tr = document.createElement('tr');
        appendTableCell(tr, currentTrades.length - (start + i));
        appendTableCell(tr, t.pair);
        appendTableCell(tr, formatDate(t.open_date));
        appendTableCell(tr, formatDate(t.close_date));
        appendTableCell(tr, t.is_short ? 'SHORT' : 'LONG');
        appendTableCell(tr, Number.isFinite(t.open_rate) ? t.open_rate.toFixed(6) : 'N/A');
        appendTableCell(tr, Number.isFinite(t.close_rate) ? t.close_rate.toFixed(6) : 'N/A');
        appendTableCell(tr, formatReturnRatio(t.profit_ratio), t.profit_abs > 0 ? 'text-green' : t.profit_abs < 0 ? 'text-red' : '');
        appendTableCell(tr, stakeMoney(t.profit_abs), t.profit_abs > 0 ? 'text-green' : t.profit_abs < 0 ? 'text-red' : '');
        appendTableCell(tr, formatDuration(t.trade_duration));
        fragment.appendChild(tr);
    });

    tbody.replaceChildren();
    tbody.appendChild(fragment);

    renderPagination(totalPages);
}

function renderPagination(totalPages) {
    const container = document.getElementById('tradesPagination');
    let html = '';

    if (totalPages > 1) {
        html += `<button onclick="changePage(${currentPage - 1})" ${currentPage === 1 ? 'disabled' : ''}>Prev</button>`;
        html += `<span>Page ${currentPage} of ${totalPages}</span>`;
        html += `<button onclick="changePage(${currentPage + 1})" ${currentPage === totalPages ? 'disabled' : ''}>Next</button>`;
    }

    container.innerHTML = html;
}

function changePage(page) {
    if (page < 1 || page > Math.ceil(currentTrades.length / itemsPerPage)) return;
    currentPage = page;
    updateTradesTable();
}

// Add click handlers to headers for sorting
document.querySelectorAll('#tradesTable th').forEach(th => {
    th.style.cursor = 'pointer';
    th.addEventListener('click', () => {
        const field = th.dataset.field; // Ensure headers have data-field attributes
        if (!field) return;

        if (sortField === field) {
            sortDirection = sortDirection === 'asc' ? 'desc' : 'asc';
        } else {
            sortField = field;
            sortDirection = 'desc';
        }
        updateTradesTable();
    });
});

function stakeUnit(currency = window.currentStrategyData?.stake_currency) {
    // Tooltip formatters build HTML. Allow only a plain currency symbol.
    return typeof currency === 'string' && /^[a-zA-Z0-9._-]{1,24}$/.test(currency) ? currency : 'stake currency';
}

function stakeAmount(value, currency) {
    if (!Number.isFinite(value)) return 'N/A';
    const digits = ['BTC', 'ETH', 'XBT'].includes(currency?.toUpperCase?.()) ||
        (value !== 0 && Math.abs(value) < 0.01) ? 8 : 2;
    return value.toFixed(digits);
}

function stakeMoney(value, currency = window.currentStrategyData?.stake_currency) {
    return Number.isFinite(value) ? `${stakeAmount(value, currency)} ${stakeUnit(currency)}` : 'N/A';
}

function renderPairsTable(trades, currency) {
    const pairs = Object.create(null);
    const unit = stakeUnit(currency);
    document.getElementById('pairTotal').textContent = `Total Profit (${unit})`;
    document.getElementById('pairMean').textContent = `Avg Profit (${unit})`;
    trades.forEach(t => {
        if (!pairs[t.pair]) pairs[t.pair] = { ratio: 0, count: 0, known: 0, wins: 0, profit: 0, duration: 0 };
        pairs[t.pair].count++;
        if (Number.isFinite(t.profit_abs)) pairs[t.pair].known++;
        if (t.profit_abs > 0) pairs[t.pair].wins++;
        pairs[t.pair].profit += Number.isFinite(t.profit_abs) ? t.profit_abs : NaN;
        pairs[t.pair].ratio += Number.isFinite(t.profit_ratio) ? t.profit_ratio : NaN;
        pairs[t.pair].duration += t.trade_duration;
    });

    const tbody = document.getElementById('pairsBody');
    tbody.replaceChildren();
    Object.entries(pairs)
        .sort((a, b) => b[1].profit - a[1].profit)
        .forEach(([pair, stats]) => {
            const row = document.createElement('tr');
            appendTableCell(row, pair);
            appendTableCell(row, stats.count);
            appendTableCell(row, stats.known ? `${((stats.wins / stats.known) * 100).toFixed(1)}%` : 'N/A');
            appendTableCell(row, stakeAmount(stats.profit, currency), stats.profit > 0 ? 'text-green' : 'text-red');
            appendTableCell(row, stakeAmount(stats.profit / stats.count, currency));
            appendTableCell(row, formatReturnRatio(stats.ratio / stats.count));
            appendTableCell(row, formatDuration(stats.duration / stats.count));
            tbody.appendChild(row);
        });
}

// --- Utilities ---

function formatDate(str) {
    return new Date(str).toLocaleString();
}

function formatDuration(minutes) {
    if (!Number.isFinite(minutes) || minutes < 0) return 'N/A';
    if (minutes < 60) return Math.round(minutes) + 'm';
    return (minutes / 60).toFixed(1) + 'h';
}

function renderDistributionChart(trades) {
    const chartDom = document.getElementById('distributionChart');
    if (!chartDom) return;

    const theme = getChartTheme();

    // Create profit buckets
    const buckets = {};
    const bucketSize = 2; // 2% buckets

    trades.forEach(t => {
        const profitPct = t.profit_ratio * 100;
        const bucket = Math.floor(profitPct / bucketSize) * bucketSize;
        buckets[bucket] = (buckets[bucket] || 0) + 1;
    });

    const sortedBuckets = Object.keys(buckets).sort((a, b) => parseFloat(a) - parseFloat(b));

    const option = {
        tooltip: {
            trigger: 'axis',
            formatter: (params) => {
                const bucket = parseFloat(params[0].name);
                return `${bucket}% to ${bucket + bucketSize}%<br/>Trades: ${params[0].value}`;
            }
        },
        grid: { left: '1%', right: '1%', bottom: '10%', top: '5%', containLabel: true },
        xAxis: {
            type: 'category',
            data: sortedBuckets.map(b => `${b}%`),
            axisLabel: { ...theme.axisLabel, rotate: 45 }
        },
        yAxis: { type: 'value', name: 'Count', axisLabel: theme.axisLabel, nameTextStyle: theme.nameTextStyle, splitLine: theme.splitLine },
        series: [{
            name: 'Trades',
            type: 'bar',
            data: sortedBuckets.map(b => ({
                value: buckets[b],
                itemStyle: { color: parseFloat(b) >= 0 ? '#22c55e' : '#ef4444' }
            }))
        }]
    };

    initChart(chartDom, option);
}

function renderPairComparisonChart(trades) {
    const chartDom = document.getElementById('pairComparisonChart');
    if (!chartDom) return;

    const theme = getChartTheme();

    // Aggregate by pair
    const pairs = {};
    trades.forEach(t => {
        if (!pairs[t.pair]) pairs[t.pair] = { profit: 0, count: 0 };
        pairs[t.pair].profit += t.profit_abs;
        pairs[t.pair].count++;
    });

    // Sort by profit (descending) and include all pairs
    const sorted = Object.entries(pairs)
        .sort((a, b) => b[1].profit - a[1].profit);

    const option = {
        tooltip: {
            trigger: 'axis',
            formatter: (params) => {
                return `${params[0].name}<br/>Profit: ${stakeMoney(params[0].value)}<br/>Trades: ${pairs[params[0].name].count}`;
            }
        },
        grid: { left: '1%', right: '1%', bottom: '12%', top: '5%', containLabel: true },
        xAxis: {
            type: 'category',
            data: sorted.map(p => p[0]),
            axisLabel: {
                ...theme.axisLabel,
                rotate: 45,
                interval: 0 // show all labels when possible
            },
            nameTextStyle: theme.nameTextStyle
        },
        yAxis: { type: 'value', name: 'Total Profit', axisLabel: theme.axisLabel, nameTextStyle: theme.nameTextStyle, splitLine: theme.splitLine },
        series: [{
            name: 'Profit',
            type: 'bar',
            data: sorted.map(p => ({
                value: p[1].profit,
                itemStyle: { color: p[1].profit >= 0 ? '#22c55e' : '#ef4444' }
            }))
        }],
        dataZoom: getDataZoom(30)
    };

    initChart(chartDom, option);
}

function renderDurationChart(trades) {
    const chartDom = document.getElementById('durationChart');
    if (!chartDom) return;

    const theme = getChartTheme();

    // StratScorer methodology: Keep durations in MINUTES (no conversion to hours)
    const durationsInMinutes = trades.map(trade => trade.trade_duration); // Already in minutes from Freqtrade

    // StratScorer methodology: Use exactly 50 bins
    const numBins = 50;
    const maxDuration = Math.max(...durationsInMinutes);
    const minDuration = Math.min(...durationsInMinutes);
    const range = maxDuration - minDuration;
    const binSize = range / numBins;

    // Create histogram bins with StratScorer methodology
    const bins = [];
    let cumulativeCount = 0;

    for (let i = 0; i < numBins; i++) {
        const binStart = minDuration + (i * binSize);
        const binEnd = binStart + binSize;
        const binCenter = binStart + (binSize / 2);

        // Filter trades that fall into this bin (StratScorer methodology)
        const tradesInBin = trades.filter(trade => {
            const duration = trade.trade_duration;
            return duration >= binStart && (i === numBins - 1 ? duration <= binEnd : duration < binEnd);
        });

        const count = tradesInBin.length;
        cumulativeCount += count;

        // Calculate bin statistics
        const avgProfit = tradesInBin.length > 0
            ? tradesInBin.reduce((sum, trade) => sum + trade.profit_abs, 0) / tradesInBin.length
            : 0;
        const winningTrades = tradesInBin.filter(trade => trade.profit_abs > 0).length;
        const winRate = tradesInBin.length > 0 ? (winningTrades / tradesInBin.length) * 100 : 0;

        // StratScorer format: Show durations in minutes (not hours/days)
        const binLabel = `${Math.round(binCenter)}min`;

        bins.push({
            binStart,
            binEnd,
            binCenter,
            binLabel,
            count,
            cumulativeCount,
            cumulativePercentage: (cumulativeCount / trades.length) * 100,
            avgProfit,
            winRate
        });
    }

    // Calculate summary statistics
    const totalTrades = trades.length;
    const avgDuration = durationsInMinutes.reduce((sum, d) => sum + d, 0) / totalTrades;
    const sortedDurations = [...durationsInMinutes].sort((a, b) => a - b);
    const median = totalTrades % 2 === 0
        ? (sortedDurations[totalTrades / 2 - 1] + sortedDurations[totalTrades / 2]) / 2
        : sortedDurations[Math.floor(totalTrades / 2)];

    const option = {
        tooltip: {
            trigger: 'axis',
            axisPointer: {
                type: 'cross',
                crossStyle: {
                    color: '#999',
                    opacity: 0.5,
                    type: 'dashed',
                    width: 1
                }
            },
            formatter: (params) => {
                if (!params || params.length === 0) return '';

                const dataIndex = params[0].dataIndex;
                const binData = bins[dataIndex];
                if (!binData) return '';

                return `
                    <div style="font-size: 12px;">
                        <div style="font-weight: bold; margin-bottom: 8px;">
                            Duration: ${Math.round(binData.binStart)}-${Math.round(binData.binEnd)} minutes
                        </div>
                        <div>
                            Trades: <strong style="color: #3b82f6;">${binData.count}</strong><br/>
                            Cumulative: <strong style="color: #ef4444;">${binData.cumulativePercentage.toFixed(1)}%</strong><br/>
                            Avg Profit: <strong style="color: ${binData.avgProfit >= 0 ? '#22c55e' : '#ef4444'};">${stakeMoney(binData.avgProfit)}</strong><br/>
                            Win Rate: <strong style="color: #22c55e;">${binData.winRate.toFixed(1)}%</strong>
                        </div>
                    </div>
                `;
            }
        },
        legend: {
            data: ['Number of Trades', 'Cumulative %'],
            top: 'bottom',
            textStyle: theme.legendTextStyle
        },
        grid: { left: '8%', right: '8%', bottom: '80px', top: '5%', containLabel: false },
        xAxis: {
            type: 'category',
            data: bins.map(bin => `${Math.round(bin.binCenter)}min`),
            // name: 'Trade Duration (minutes)',
            nameLocation: 'middle',
            nameGap: 25,
            axisLabel: {
                ...theme.axisLabel,
                interval: Math.max(1, Math.floor(bins.length / 12)),
                rotate: 0
            },
            nameTextStyle: theme.nameTextStyle
        },
        yAxis: [
            {
                type: 'value',
                name: 'Number of Trades',
                position: 'left',
                axisLabel: theme.axisLabel,
                splitLine: theme.splitLine,
                nameTextStyle: theme.nameTextStyle
            },
            {
                type: 'value',
                name: 'Cumulative %',
                position: 'right',
                min: 0,
                max: 100,
                axisLabel: {
                    ...theme.axisLabel,
                    formatter: (value) => `${value}%`
                },
                splitLine: { show: false },
                nameTextStyle: theme.nameTextStyle
            }
        ],
        series: [
            {
                name: 'Number of Trades',
                type: 'bar',
                yAxisIndex: 0,
                data: bins.map(bin => bin.count),
                itemStyle: {
                    color: '#3b82f6',
                    opacity: 0.9,
                    borderWidth: 0
                },
                emphasis: {
                    itemStyle: {
                        color: '#2563eb',
                        opacity: 1
                    }
                }
            },
            {
                name: 'Cumulative %',
                type: 'line',
                yAxisIndex: 1,
                data: bins.map(bin => bin.cumulativePercentage),
                smooth: true,
                symbol: 'none',
                lineStyle: {
                    color: '#ef4444',
                    width: 2
                },
                emphasis: {
                    focus: 'series',
                    symbolSize: 8,
                    itemStyle: {
                        color: '#ef4444',
                        borderWidth: 0
                    }
                }
            }
        ],
        dataZoom: getDataZoom(30)
    };

    initChart(chartDom, option);
}

function renderEntryExitPieCharts(trades) {
    const theme = getChartTheme();
    const { textColor, labelColor } = theme;

    // StratScorer-compatible color palette (tab20.colors)
    const STRATSCORER_COLORS = [
        '#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd',
        '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf',
        '#aec7e8', '#ffbb78', '#98df8a', '#ff9896', '#c5b0d5',
        '#c49c94', '#f7b6d3', '#c7c7c7', '#dbdb8d', '#9edae5'
    ];

    // Process entry tags data (StratScorer methodology)
    const enterTagCounts = new Map();
    trades.forEach(trade => {
        const tag = trade.enter_tag || 'unknown';
        const existing = enterTagCounts.get(tag) || { count: 0, totalProfit: 0 };
        enterTagCounts.set(tag, {
            count: existing.count + 1,
            totalProfit: existing.totalProfit + trade.profit_abs
        });
    });

    // Convert to pie chart data
    const entryTagData = Array.from(enterTagCounts.entries())
        .map(([tag, stats], index) => ({
            name: tag,
            value: stats.count,
            percentage: (stats.count / trades.length) * 100,
            avgProfit: stats.totalProfit / stats.count,
            itemStyle: { color: STRATSCORER_COLORS[index % STRATSCORER_COLORS.length] }
        }))
        .filter(item => item.value > 0)
        .sort((a, b) => b.value - a.value);

    // Process exit reasons data (StratScorer methodology)
    const exitReasonCounts = new Map();
    trades.forEach(trade => {
        const reason = trade.exit_reason || 'unknown';
        const existing = exitReasonCounts.get(reason) || { count: 0, totalProfit: 0 };
        exitReasonCounts.set(reason, {
            count: existing.count + 1,
            totalProfit: existing.totalProfit + trade.profit_abs
        });
    });

    // Convert to pie chart data
    const exitReasonData = Array.from(exitReasonCounts.entries())
        .map(([reason, stats], index) => ({
            name: reason,
            value: stats.count,
            percentage: (stats.count / trades.length) * 100,
            avgProfit: stats.totalProfit / stats.count,
            itemStyle: { color: STRATSCORER_COLORS[index % STRATSCORER_COLORS.length] }
        }))
        .filter(item => item.value > 0)
        .sort((a, b) => b.value - a.value);

    // Render Entry Tags Pie Chart
    const entryChartDom = document.getElementById('entryPieChart');
    if (entryChartDom) {
        const entryOption = {
            tooltip: {
                trigger: 'item',
                formatter: (params) => {
                    const data = params.data;
                    const profitColor = data.avgProfit >= 0 ? '#22c55e' : '#ef4444';
                    return `${data.name}<br/>Trades: ${data.value} (${data.percentage.toFixed(1)}%)<br/>Avg Profit: <span style="color: ${profitColor}">${data.avgProfit >= 0 ? '+' : ''}${stakeMoney(data.avgProfit)}</span>`;
                }
            },
            legend: {
                orient: 'horizontal',
                bottom: 0,
                data: entryTagData.map(d => d.name),
                textStyle: theme.legendTextStyle
            },
            series: [{
                name: 'Entry Tags',
                type: 'pie',
                radius: '65%',
                center: ['50%', '45%'],
                data: entryTagData,
                emphasis: {
                    itemStyle: {
                        shadowBlur: 10,
                        shadowOffsetX: 0,
                        shadowColor: 'rgba(0, 0, 0, 0.3)',
                        borderWidth: 0
                    }
                },
                label: {
                    formatter: '{d}%',
                    fontSize: 11,
                    color: labelColor
                },
                labelLine: {
                    smooth: true,
                    lineStyle: { width: 1 }
                },
                animationType: 'scale',
                animationEasing: 'elasticOut',
                animationDelay: (idx) => idx * 50
            }]
        };
        initChart(entryChartDom, entryOption);
    }

    // Render Exit Reasons Pie Chart
    const exitChartDom = document.getElementById('exitPieChart');
    if (exitChartDom) {
        const exitOption = {
            tooltip: {
                trigger: 'item',
                formatter: (params) => {
                    const data = params.data;
                    const profitColor = data.avgProfit >= 0 ? '#22c55e' : '#ef4444';
                    return `${data.name}<br/>Trades: ${data.value} (${data.percentage.toFixed(1)}%)<br/>Avg Profit: <span style="color: ${profitColor}">${data.avgProfit >= 0 ? '+' : ''}${stakeMoney(data.avgProfit)}</span>`;
                }
            },
            legend: {
                orient: 'horizontal',
                bottom: 0,
                data: exitReasonData.map(d => d.name),
                textStyle: theme.legendTextStyle
            },
            series: [{
                name: 'Exit Reasons',
                type: 'pie',
                radius: '65%',
                center: ['50%', '45%'],
                data: exitReasonData,
                emphasis: {
                    itemStyle: {
                        shadowBlur: 10,
                        shadowOffsetX: 0,
                        shadowColor: 'rgba(0, 0, 0, 0.3)',
                        borderWidth: 0
                    }
                },
                label: {
                    formatter: '{d}%',
                    fontSize: 11,
                    color: labelColor
                },
                labelLine: {
                    smooth: true,
                    lineStyle: { width: 1 }
                },
                animationType: 'scale',
                animationEasing: 'elasticOut',
                animationDelay: (idx) => idx * 50
            }]
        };
        initChart(exitChartDom, exitOption);
    }
}

function renderEntryExitStackedBarChart(trades) {
    const chartDom = document.getElementById('entryExitStackedChart');
    if (!chartDom) return;

    const theme = getChartTheme();

    // StratScorer tab10 color palette
    const STRATSCORER_TAB10_COLORS = [
        '#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd',
        '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf'
    ];

    // Aggregate flows for Sankey diagram
    const flowMap = new Map();

    trades.forEach(trade => {
        const enterTag = trade.enter_tag || 'unknown';
        const exitReason = trade.exit_reason || 'unknown';
        const key = `${enterTag}|${exitReason}`;

        flowMap.set(key, (flowMap.get(key) || 0) + 1);
    });

    // Convert to array and sort by count
    const flows = Array.from(flowMap.entries())
        .map(([key, count]) => {
            const [enterTag, exitReason] = key.split('|');
            return { enterTag, exitReason, count };
        })
        .sort((a, b) => b.count - a.count);

    // Build node list (entry nodes on left, exit nodes on right)
    const entryNodes = [...new Set(flows.map(f => f.enterTag))].sort();
    const exitNodes = [...new Set(flows.map(f => f.exitReason))].sort();

    const labels = [...entryNodes, ...exitNodes];
    const labelToIndex = {};
    labels.forEach((label, i) => { labelToIndex[label] = i; });

    // Map flows to indices
    const sources = flows.map(f => labelToIndex[f.enterTag]);
    const targets = flows.map(f => labelToIndex[f.exitReason]);
    const values = flows.map(f => f.count);

    // Assign colors based on entry nodes (left side)
    const nodeColors = labels.map((label, index) => {
        if (index < entryNodes.length) {
            // Entry nodes - use blue shades
            return STRATSCORER_TAB10_COLORS[index % STRATSCORER_TAB10_COLORS.length];
        } else {
            // Exit nodes - use complementary colors
            const exitIndex = index - entryNodes.length;
            return STRATSCORER_TAB10_COLORS[(exitIndex + 5) % STRATSCORER_TAB10_COLORS.length];
        }
    });

    const option = {
        tooltip: {
            trigger: 'item',
            triggerOn: 'mousemove',
            formatter: (params) => {
                if (params.dataType === 'edge') {
                    return `${params.data.source} → ${params.data.target}<br/>Trades: <strong>${params.value}</strong>`;
                } else if (params.dataType === 'node') {
                    return `${params.name}<br/>Total: <strong>${params.value}</strong>`;
                }
                return '';
            }
        },
        series: [{
            type: 'sankey',
            layout: 'none',
            emphasis: {
                focus: 'adjacency'
            },
            data: labels.map((label, index) => ({
                name: label,
                itemStyle: {
                    color: nodeColors[index]
                }
            })),
            links: flows.map((flow, index) => ({
                source: flow.enterTag,
                target: flow.exitReason,
                value: flow.count
            })),
            lineStyle: {
                color: 'gradient',
                curveness: 0.5,
                opacity: 0.3
            },
            itemStyle: {
                borderWidth: 1,
                borderColor: theme.textColor || '#333'
            },
            label: {
                color: theme.textColor || '#333',
                fontSize: 11,
                position: 'right'
            },
            left: '5%',
            right: '20%',
            top: '5%',
            bottom: '5%',
            nodeWidth: 20,
            nodeGap: 12
        }]
    };

    initChart(chartDom, option);
}

function renderSignalProfitabilityCharts(trades) {
    const theme = getChartTheme();

    // StratScorer tab10 color palette
    const STRATSCORER_TAB10_COLORS = [
        '#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd',
        '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf'
    ];

    // Helper function to format currency values for Y-axis
    const formatCurrency = (value) => {
        if (Math.abs(value) >= 1000) {
            return `${(value / 1000).toFixed(1)}k`;
        }
        return Math.abs(value) < 1 ? stakeAmount(value, stakeUnit()) : value.toFixed(0);
    };

    // Helper function to get bar color (StratScorer: tab10 for signals, red for Total)
    const getBarColor = (isTotal, index) => {
        if (isTotal) {
            return '#d62728'; // Red for Total (StratScorer style)
        }
        return STRATSCORER_TAB10_COLORS[index % STRATSCORER_TAB10_COLORS.length];
    };

    // Process entry signal profitability (StratScorer methodology)
    const entryGroups = new Map();
    trades.forEach(trade => {
        const enterTag = trade.enter_tag || 'unknown';
        const existing = entryGroups.get(enterTag) || { totalProfit: 0, tradeCount: 0 };
        entryGroups.set(enterTag, {
            totalProfit: existing.totalProfit + trade.profit_abs,
            tradeCount: existing.tradeCount + 1
        });
    });

    // Convert to chart data format and sort by total profit descending
    const entryProfitabilityData = Array.from(entryGroups.entries())
        .map(([signal, stats]) => ({
            signal,
            totalProfit: stats.totalProfit,
            tradeCount: stats.tradeCount,
            avgProfit: stats.totalProfit / stats.tradeCount,
            isTotal: false
        }))
        .sort((a, b) => b.totalProfit - a.totalProfit);

    // Add "Total" row (StratScorer methodology)
    const totalProfit = trades.reduce((sum, trade) => sum + trade.profit_abs, 0);
    entryProfitabilityData.push({
        signal: 'Total',
        totalProfit: totalProfit,
        tradeCount: trades.length,
        avgProfit: totalProfit / trades.length,
        isTotal: true
    });

    // Process exit signal profitability (StratScorer methodology)
    const exitGroups = new Map();
    trades.forEach(trade => {
        const exitReason = trade.exit_reason || 'unknown';
        const existing = exitGroups.get(exitReason) || { totalProfit: 0, tradeCount: 0 };
        exitGroups.set(exitReason, {
            totalProfit: existing.totalProfit + trade.profit_abs,
            tradeCount: existing.tradeCount + 1
        });
    });

    // Convert to chart data format and sort by total profit descending
    const exitProfitabilityData = Array.from(exitGroups.entries())
        .map(([signal, stats]) => ({
            signal,
            totalProfit: stats.totalProfit,
            tradeCount: stats.tradeCount,
            avgProfit: stats.totalProfit / stats.tradeCount,
            isTotal: false
        }))
        .sort((a, b) => b.totalProfit - a.totalProfit);

    // Add "Total" row (StratScorer methodology)
    exitProfitabilityData.push({
        signal: 'Total',
        totalProfit: totalProfit,
        tradeCount: trades.length,
        avgProfit: totalProfit / trades.length,
        isTotal: true
    });

    // Render Entry Signal Profitability Chart
    const entryChartDom = document.getElementById('entryProfitabilityChart');
    if (entryChartDom) {
        const entryOption = {
            grid: {
                left: '10%',
                right: '3%',
                bottom: '25%', // More space for rotated labels
                top: '10%',
                containLabel: true
            },
            xAxis: {
                type: 'category',
                data: entryProfitabilityData.map(d => d.signal),
                axisLabel: {
                    ...theme.axisLabel,
                    rotate: -45,
                    margin: 8
                },
                axisTick: {
                    alignWithLabel: true
                }
            },
            yAxis: {
                type: 'value',
                name: `Total Profit (${stakeUnit()})`,
                nameLocation: 'middle',
                nameGap: 50,
                nameTextStyle: theme.nameTextStyle,
                axisLabel: {
                    ...theme.axisLabel,
                    formatter: formatCurrency
                },
                splitLine: {
                    ...theme.splitLine,
                    lineStyle: { ...theme.splitLine.lineStyle, type: 'dashed' }
                }
            },
            tooltip: {
                trigger: 'axis',
                axisPointer: {
                    type: 'shadow',
                    shadowStyle: {
                        opacity: 0.3
                    }
                },
                formatter: (params) => {
                    const dataItem = entryProfitabilityData[params[0].dataIndex];
                    const profitColor = dataItem.totalProfit >= 0 ? '#22c55e' : '#ef4444';
                    const avgProfitColor = dataItem.avgProfit >= 0 ? '#22c55e' : '#ef4444';
                    const performanceLabel = dataItem.totalProfit >= 0 ? 'Profitable' : 'Loss-making';

                    return `
                        <div style="padding: 8px;">
                            <div style="font-weight: bold; margin-bottom: 4px;">
                                ${dataItem.isTotal ? 'Total Performance' : `Signal: ${dataItem.signal}`}
                            </div>
                            <div>Total Profit: <strong style="color: ${profitColor}">
                                ${dataItem.totalProfit >= 0 ? '+' : ''}${stakeMoney(dataItem.totalProfit)}
                            </strong></div>
                            <div>Trade Count: <strong>${dataItem.tradeCount}</strong></div>
                            <div>Avg Profit: <strong style="color: ${avgProfitColor}">
                                ${dataItem.avgProfit >= 0 ? '+' : ''}${stakeMoney(dataItem.avgProfit)}
                            </strong></div>
                            ${!dataItem.isTotal ? `<div>Performance: <strong style="color: ${profitColor}">
                                ${performanceLabel}
                            </strong></div>` : ''}
                        </div>
                    `;
                }
            },
            series: [{
                type: 'bar',
                data: entryProfitabilityData.map((item, index) => ({
                    value: item.totalProfit,
                    itemStyle: {
                        color: getBarColor(item.isTotal, index),
                        borderWidth: 0
                    }
                })),
                emphasis: {
                    itemStyle: {
                        shadowBlur: 10,
                        shadowColor: 'rgba(0, 0, 0, 0.3)'
                    }
                },
                animationDelay: (idx) => idx * 30
            }]
        };
        initChart(entryChartDom, entryOption);
    }

    // Render Exit Signal Profitability Chart
    const exitChartDom = document.getElementById('exitProfitabilityChart');
    if (exitChartDom) {
        const exitOption = {
            grid: {
                left: '10%',
                right: '3%',
                bottom: '25%', // More space for rotated labels
                top: '10%',
                containLabel: true
            },
            xAxis: {
                type: 'category',
                data: exitProfitabilityData.map(d => d.signal),
                axisLabel: {
                    ...theme.axisLabel,
                    rotate: -45,
                    margin: 8
                },
                axisTick: {
                    alignWithLabel: true
                }
            },
            yAxis: {
                type: 'value',
                name: `Total Profit (${stakeUnit()})`,
                nameLocation: 'middle',
                nameGap: 50,
                nameTextStyle: theme.nameTextStyle,
                axisLabel: {
                    ...theme.axisLabel,
                    formatter: formatCurrency
                },
                splitLine: {
                    ...theme.splitLine,
                    lineStyle: { ...theme.splitLine.lineStyle, type: 'dashed' }
                }
            },
            tooltip: {
                trigger: 'axis',
                axisPointer: {
                    type: 'shadow',
                    shadowStyle: {
                        opacity: 0.3
                    }
                },
                formatter: (params) => {
                    const dataItem = exitProfitabilityData[params[0].dataIndex];
                    const profitColor = dataItem.totalProfit >= 0 ? '#22c55e' : '#ef4444';
                    const avgProfitColor = dataItem.avgProfit >= 0 ? '#22c55e' : '#ef4444';
                    const performanceLabel = dataItem.totalProfit >= 0 ? 'Profitable' : 'Loss-making';

                    return `
                        <div style="padding: 8px;">
                            <div style="font-weight: bold; margin-bottom: 4px;">
                                ${dataItem.isTotal ? 'Total Performance' : `Signal: ${dataItem.signal}`}
                            </div>
                            <div>Total Profit: <strong style="color: ${profitColor}">
                                ${dataItem.totalProfit >= 0 ? '+' : ''}${stakeMoney(dataItem.totalProfit)}
                            </strong></div>
                            <div>Trade Count: <strong>${dataItem.tradeCount}</strong></div>
                            <div>Avg Profit: <strong style="color: ${avgProfitColor}">
                                ${dataItem.avgProfit >= 0 ? '+' : ''}${stakeMoney(dataItem.avgProfit)}
                            </strong></div>
                            ${!dataItem.isTotal ? `<div>Performance: <strong style="color: ${profitColor}">
                                ${performanceLabel}
                            </strong></div>` : ''}
                        </div>
                    `;
                }
            },
            series: [{
                type: 'bar',
                data: exitProfitabilityData.map((item, index) => ({
                    value: item.totalProfit,
                    itemStyle: {
                        color: getBarColor(item.isTotal, index),
                        borderWidth: 0
                    }
                })),
                emphasis: {
                    itemStyle: {
                        shadowBlur: 10,
                        shadowColor: 'rgba(0, 0, 0, 0.3)'
                    }
                },
                animationDelay: (idx) => idx * 30
            }]
        };
        initChart(exitChartDom, exitOption);
    }
}

// --- Calculation Functions ---

function calculateDailyStats(trades) {
    const daily = {};
    let totalProfit = 0;

    trades.forEach(t => {
        const date = t.close_date.slice(0, 10);
        if (!daily[date]) {
            daily[date] = { profit_abs: 0, profit_pct: 0, count: 0, wins: 0, losses: 0, draws: 0 };
        }
        daily[date].profit_abs += t.profit_abs;
        daily[date].profit_pct += t.profit_ratio;
        daily[date].count++;
        if (t.profit_abs > 0) daily[date].wins++;
        else if (t.profit_abs < 0) daily[date].losses++;
        else daily[date].draws++;

        totalProfit += t.profit_abs;
    });

    const days = Object.values(daily);
    if (days.length === 0) return {};

    const profitDays = days.filter(d => d.profit_abs > 0);
    const lossDays = days.filter(d => d.profit_abs < 0);
    const drawDays = days.filter(d => d.profit_abs === 0);

    return {
        daily_avg_profit: totalProfit / days.length,
        daily_avg_trades: trades.length / days.length,
        best_day: Math.max(...days.map(d => d.profit_pct)),
        worst_day: Math.min(...days.map(d => d.profit_pct)),
        winning_days: profitDays.length,
        losing_days: lossDays.length,
        draw_days: drawDays.length,
        daily_data: daily // For charts
    };
}

function calculateStreaks(trades) {
    let maxWinStreak = 0;
    let maxLossStreak = 0;
    let currentWinStreak = 0;
    let currentLossStreak = 0;

    // Sort by close date
    const sortedTrades = [...trades].sort((a, b) => new Date(a.close_date) - new Date(b.close_date));

    sortedTrades.forEach(t => {
        if (t.profit_abs > 0) {
            currentWinStreak++;
            currentLossStreak = 0;
            if (currentWinStreak > maxWinStreak) maxWinStreak = currentWinStreak;
        } else if (t.profit_abs < 0) {
            currentLossStreak++;
            currentWinStreak = 0;
            if (currentLossStreak > maxLossStreak) maxLossStreak = currentLossStreak;
        } else {
            currentWinStreak = 0;
            currentLossStreak = 0;
        }
    });

    return { maxWinStreak, maxLossStreak };
}

function calculateTagPerformance(trades) {
    const tags = {};
    trades.forEach(t => {
        const tag = t.enter_tag || 'Other';
        if (!tags[tag]) tags[tag] = { count: 0, profit_abs: 0, profit_pct: 0 };
        tags[tag].count++;
        tags[tag].profit_abs += t.profit_abs;
        tags[tag].profit_pct += t.profit_ratio;
    });

    // Calculate averages
    Object.keys(tags).forEach(tag => {
        tags[tag].avg_profit_pct = tags[tag].profit_pct / tags[tag].count;
    });

    return tags;
}

function calculateExitReasonPerformance(trades) {
    const reasons = {};
    trades.forEach(t => {
        const reason = t.exit_reason || 'Other';
        if (!reasons[reason]) reasons[reason] = { count: 0, profit_abs: 0, profit_pct: 0 };
        reasons[reason].count++;
        reasons[reason].profit_abs += t.profit_abs;
        reasons[reason].profit_pct += t.profit_ratio;
    });

    // Calculate averages
    Object.keys(reasons).forEach(r => {
        reasons[r].avg_profit_pct = reasons[r].profit_pct / reasons[r].count;
    });

    return reasons;
}

// Store chart instances to resize them
const chartInstances = {};
const chartResizeObservers = {};

function initChart(dom, option) {
    if (chartInstances[dom.id]) {
        chartInstances[dom.id].dispose();
    }
    if (chartResizeObservers[dom.id]) {
        chartResizeObservers[dom.id].disconnect();
    }
    const chart = echarts.init(dom);
    chart.setOption(option);
    chartInstances[dom.id] = chart;
    if (typeof ResizeObserver !== 'undefined') {
        const observer = new ResizeObserver(entries => {
            const box = entries[0]?.contentRect;
            if (box && box.width > 0 && box.height > 0) chart.resize();
        });
        observer.observe(dom);
        chartResizeObservers[dom.id] = observer;
    }
    window.addEventListener('resize', () => chart.resize());
    return chart;
}

function switchTab(tabName) {
    // This handles the inner tabs (Trades vs Pairs)
    // Scope selector to only this section to avoid conflict with main tabs
    const container = document.querySelector('.tables-section');
    container.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
    container.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active'));

    document.getElementById(tabName + 'Tab').classList.add('active');
    event.target.classList.add('active');
}

function switchReportTab(tabName) {
    // Hide all tab contents
    // Use a more specific selector that doesn't rely on being a direct child of body
    const container = document.querySelector('.report-container');
    // Only select direct children tab-content to avoid hiding inner tabs
    // Since querySelectorAll doesn't support direct child selector easily without scope,
    // we can filter or just use a class that is specific to top-level tabs if we had one.
    // But actually, the inner tabs are inside .tables-section, so they are deeper.
    // Let's use the > combinator with the container we found.

    // Alternative: Add a specific class to top-level tabs in HTML, but let's stick to JS fix for now.
    // We can iterate over children of report-container.

    Array.from(container.children).forEach(child => {
        if (child.classList.contains('tab-content')) {
            child.classList.remove('active');
        }
    });

    document.querySelectorAll('.report-tabs .tab-btn').forEach(el => el.classList.remove('active'));

    // Show selected tab
    document.getElementById(tabName + 'Tab').classList.add('active');
    const button = Array.from(container.querySelectorAll('.report-tabs .tab-btn'))
        .find(node => node.getAttribute('onclick') === `switchReportTab('${tabName}')`);
    button?.classList.add('active');

    const resultId = document.getElementById('resultId').value;
    if (tabName === 'regimeStress') {
        if (!window.currentRegimeStressData) loadRegimeStressData(resultId);
        window.StratScorerPeriods?.open();
    }
    if (tabName === 'btcBenchmark' && !window.currentBTCBenchmarkData) loadBTCBenchmarkData(resultId);

    // Charts initialized inside hidden tabs measure a near-zero width. Resize
    // after the selected tab participates in layout for the first time.
    if (tabName === 'activity' || ['charts', 'validation', 'regimeStress', 'btcBenchmark'].includes(tabName)) {
        requestAnimationFrame(() => requestAnimationFrame(() => {
            Object.values(chartInstances).forEach(chart => {
                chart.resize();
            });
        }));
    }
}

function analysisNumber(value, digits = 2, suffix = '') {
    if (value == null || value === '') return 'N/A';
    return Number.isFinite(Number(value)) ? `${Number(value).toFixed(digits)}${suffix}` : 'N/A';
}

function fillTextTable(selector, rows) {
    const body = document.querySelector(selector);
    if (!body) return;
    body.replaceChildren();
    rows.forEach(values => {
        const row = document.createElement('tr');
        values.forEach(value => appendTextElement(row, 'td', String(value)));
        body.appendChild(row);
    });
}

async function loadRegimeStressData(id) {
    const status = document.getElementById('regimeStressStatus');
    status.textContent = 'Calculating deterministic regime and stress diagnostics...';
    try {
        const response = await fetch(`/api/result/${id}/regime-stress`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Regime analysis failed');
        window.currentRegimeStressData = data;
        renderRegimeStress(data);
    } catch (error) {
        status.textContent = `Regime & stress analysis unavailable: ${error.message}`;
        status.classList.add('error-container');
    }
}

function renderRegimeStress(data) {
    const status = document.getElementById('regimeStressStatus');
    status.classList.remove('error-container');
    status.replaceChildren();
    appendTextElement(status, 'strong', 'Stored-backtest diagnostics — no additional Freqtrade run');
    (data.warnings || []).forEach(warning => appendTextElement(status, 'p', warning, 'activity-warning'));
    for (const [label, c] of [['BTC entry regimes', data.coverage], ['Cost stress', data.cost_coverage]]) {
        const reasons = Object.entries(c.exclusion_reasons).map(([k, v]) => `${k} (${v})`).join(', ');
        appendTextElement(status, 'p',
            `${label} · ${c.partial ? 'Partial coverage' : 'Full coverage'} · ` +
            `${c.included_trade_count}/${c.total_trade_count} trades (${analysisNumber(c.coverage_pct, 2, '%')}) · ` +
            `${c.effective_start || '—'} – ${c.effective_end || '—'} UTC · ` +
            `requested ${c.requested_start || '—'} – ${c.requested_end || '—'} · ` +
            `${c.excluded_trade_count} excluded ${reasons}`);
    }
    const summary = document.getElementById('regimeStressSummary');
    summary.replaceChildren();
    const cards = [
        ['BTC entry trades', data.summary.trade_count],
        ['BTC entry group profit', analysisNumber(data.summary.base_profit_abs)],
        ['Break-even extra cost', analysisNumber(data.summary.break_even_additional_round_trip_bps, 1, ' bps')],
        ['Busy profitable windows', data.summary.activity_classifications?.busy_profitable || 0],
        ['Busy unprofitable windows', data.summary.activity_classifications?.busy_unprofitable || 0],
        ['Quiet windows', data.summary.activity_classifications?.quiet || 0],
    ];
    cards.forEach(([label, value]) => {
        const card = document.createElement('div'); card.className = 'activity-summary-card';
        appendTextElement(card, 'strong', String(value)); appendTextElement(card, 'span', label); summary.appendChild(card);
    });
    const regimeRows = [];
    Object.entries(data.regime_performance).forEach(([dimension, items]) => items.forEach(item => regimeRows.push([
        dimension === 'trend' ? 'BTC trend' : 'BTC volatility', item.label, item.trade_count,
        analysisNumber(item.win_rate_pct, 1, '%'), analysisNumber(item.total_profit_abs),
        analysisNumber(item.expectancy_abs), analysisNumber(item.profit_factor)
    ])));
    fillTextTable('#regimePerformanceTable tbody', regimeRows);
    fillTextTable('#activityRegimeTable tbody', (data.activity_periods || []).map(item => [
        `${item.start.slice(0, 10)} – ${item.end.slice(0, 10)}`, activityClassLabel(item.classification),
        item.trade_count, analysisNumber(item.expectancy_abs), item.dominant_btc_trend
    ]));
    fillTextTable('#dependencyStressTable tbody', (data.dependency_stress || []).map(item => [
        item.scenario, item.removed_trades, analysisNumber(item.remaining_profit_abs),
        analysisNumber(item.profit_retained_pct, 1, '%')
    ]));
    const methods = document.getElementById('regimeMethodology'); methods.replaceChildren();
    appendTextElement(methods, 'h3', 'Methods and limits');
    Object.values(data.methodology || {}).filter(Boolean).forEach(value => appendTextElement(methods, 'p', value));
    renderRegimeCharts(data);
}

function renderRegimeCharts(data) {
    const theme = getChartTheme();
    const trend = data.regime_performance?.trend || [];
    initChart(document.getElementById('regimePerformanceChart'), {
        tooltip: { trigger: 'axis' }, legend: { data: ['Profit', 'Trades'], textStyle: theme.legendTextStyle },
        grid: getZoomGrid(65), xAxis: { type: 'category', data: trend.map(item => item.label), axisLabel: theme.axisLabel },
        yAxis: [{ type: 'value', name: 'Profit', axisLabel: theme.axisLabel }, { type: 'value', name: 'Trades', minInterval: 1, axisLabel: theme.axisLabel }],
        series: [{ name: 'Profit', type: 'bar', data: trend.map(item => item.total_profit_abs), itemStyle: { color: '#2563eb' } },
            { name: 'Trades', type: 'line', yAxisIndex: 1, data: trend.map(item => item.trade_count), itemStyle: { color: '#f59e0b' } }]
    });
    const costs = data.cost_stress || [];
    initChart(document.getElementById('costStressChart'), {
        tooltip: { trigger: 'axis' }, legend: { data: ['Total return %', 'Max drawdown %'], textStyle: theme.legendTextStyle },
        grid: getZoomGrid(65), xAxis: { type: 'category', name: 'Extra round-trip bps', data: costs.map(item => item.additional_round_trip_bps), axisLabel: theme.axisLabel },
        yAxis: { type: 'value', axisLabel: { ...theme.axisLabel, formatter: '{value}%' } },
        series: [{ name: 'Total return %', type: 'line', data: costs.map(item => item.total_return_pct), itemStyle: { color: '#16a34a' } },
            { name: 'Max drawdown %', type: 'line', data: costs.map(item => item.max_realized_drawdown_pct), itemStyle: { color: '#dc2626' } }]
    });
}

async function loadBTCBenchmarkData(id) {
    const status = document.getElementById('btcBenchmarkStatus');
    status.textContent = 'Aligning realized strategy equity with daily BTC closes...';
    try {
        const response = await fetch(`/api/result/${id}/btc-benchmark`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'BTC comparison failed');
        window.currentBTCBenchmarkData = data;
        renderBTCBenchmark(data);
    } catch (error) {
        status.textContent = `BTC comparison unavailable: ${error.message}`;
        status.classList.add('error-container');
    }
}

function renderBTCBenchmark(data) {
    const status = document.getElementById('btcBenchmarkStatus');
    status.classList.remove('error-container'); status.replaceChildren();
    appendTextElement(status, 'strong', `${data.coverage.overlap_start} – ${data.coverage.overlap_end} (${data.coverage.days} UTC days)`);
    appendTextElement(status, 'p', data.coverage.alignment);
    appendTextElement(status, 'p', `BTC dataset through ${data.coverage.dataset.last_date} UTC · SHA-256 ${data.coverage.dataset.sha256}`);
    (data.warnings || []).forEach(warning => appendTextElement(status, 'p', warning, 'activity-warning'));
    const metrics = data.metrics;
    const summary = document.getElementById('btcBenchmarkSummary'); summary.replaceChildren();
    [['Strategy return', analysisNumber(metrics.strategy.total_return_pct, 1, '%')], ['BTC return', analysisNumber(metrics.btc.total_return_pct, 1, '%')],
        ['Excess return', analysisNumber(metrics.excess_total_return_pct, 1, '%')], ['Monthly outperformance', analysisNumber(metrics.monthly_outperformance_pct, 1, '%')],
        ['Daily correlation', analysisNumber(metrics.daily_correlation, 2)], ['Daily beta', analysisNumber(metrics.daily_beta, 2)]].forEach(([label, value]) => {
        const card = document.createElement('div'); card.className = 'activity-summary-card'; appendTextElement(card, 'strong', value); appendTextElement(card, 'span', label); summary.appendChild(card);
    });
    const labels = { total_return_pct: 'Total return', cagr_pct: 'CAGR', max_drawdown_pct: 'Maximum drawdown', annualized_volatility_pct: 'Annualized volatility', return_drawdown_ratio: 'Return / drawdown', longest_underwater_days: 'Longest underwater (days)' };
    fillTextTable('#btcMetricsTable tbody', Object.keys(labels).map(key => [labels[key], analysisNumber(metrics.strategy[key], key.includes('pct') ? 1 : 2, key.includes('pct') ? '%' : ''), analysisNumber(metrics.btc[key], key.includes('pct') ? 1 : 2, key.includes('pct') ? '%' : '')]));
    fillTextTable('#btcMonthlyTable tbody', (data.monthly || []).map(item => [item.month, analysisNumber(item.strategy_return_pct, 1, '%'), analysisNumber(item.btc_return_pct, 1, '%'), analysisNumber(item.excess_return_pct, 1, '%')]));
    const methods = document.getElementById('btcBenchmarkMethodology'); methods.replaceChildren(); appendTextElement(methods, 'h3', 'How to interpret this comparison');
    appendTextElement(methods, 'p', 'A strategy adds value versus passive BTC only when its return, drawdown, and consistency trade-offs suit your objective. Outperformance in this historical sample is not evidence of future outperformance.');
    renderBTCCharts(data);
}

function renderBTCCharts(data) {
    const theme = getChartTheme(), series = data.series || [], dates = series.map(item => item.date);
    const base = { tooltip: { trigger: 'axis' }, grid: getZoomGrid(70), xAxis: { type: 'category', data: dates, axisLabel: theme.axisLabel }, dataZoom: getDataZoom(15) };
    initChart(document.getElementById('btcGrowthChart'), { ...base, legend: { data: ['Strategy', 'BTC', 'Cash'], textStyle: theme.legendTextStyle }, yAxis: { type: 'value', name: 'Normalized value', axisLabel: theme.axisLabel }, series: [
        { name: 'Strategy', type: 'line', showSymbol: false, data: series.map(item => item.strategy) }, { name: 'BTC', type: 'line', showSymbol: false, data: series.map(item => item.btc) }, { name: 'Cash', type: 'line', showSymbol: false, data: series.map(item => item.cash), lineStyle: { type: 'dashed' } }
    ] });
    initChart(document.getElementById('btcDrawdownChart'), { ...base, legend: { data: ['Strategy DD', 'BTC DD'], textStyle: theme.legendTextStyle }, yAxis: { type: 'value', axisLabel: { ...theme.axisLabel, formatter: '{value}%' } }, series: [
        { name: 'Strategy DD', type: 'line', showSymbol: false, data: series.map(item => item.strategy_drawdown_pct) }, { name: 'BTC DD', type: 'line', showSymbol: false, data: series.map(item => item.btc_drawdown_pct) }
    ] });
    initChart(document.getElementById('btcRelativeChart'), { ...base, legend: { data: ['Relative wealth', '90d excess %'], textStyle: theme.legendTextStyle }, yAxis: [{ type: 'value', name: 'Strategy / BTC', axisLabel: theme.axisLabel }, { type: 'value', name: 'Excess %', axisLabel: theme.axisLabel }], series: [
        { name: 'Relative wealth', type: 'line', showSymbol: false, data: series.map(item => item.relative_wealth) }, { name: '90d excess %', type: 'line', yAxisIndex: 1, showSymbol: false, data: series.map(item => item.rolling_90d_excess_pct) }
    ] });
}

function renderPerformanceMetrics(data, chartData) {
    const { strategy: strat, comparison: comp } = data;
    const trades = strat.trades || [];

    // Calculate stats on the fly if needed
    const dailyStats = calculateDailyStats(trades);
    const streaks = calculateStreaks(trades);
    const tagPerf = calculateTagPerformance(trades);
    const exitPerf = calculateExitReasonPerformance(trades);

    // General Metrics
    renderGeneralMetrics(strat, comp, dailyStats);

    // Trade Statistics
    renderTradeStats(strat, comp, streaks, dailyStats);

    // Best/Worst Analysis
    renderBestWorstAnalysis(strat, chartData);

    // Entry/Exit Reasons
    renderEntryExitReasons(strat, tagPerf, exitPerf);
}

function renderGeneralMetrics(strat, comp, dailyStats) {
    const container = document.getElementById('generalMetrics');

    const getVal = (key) => {
        const val = strat[key] ?? comp?.[key];
        return val !== undefined ? val : 'N/A';
    };

    const metrics = [
        { label: 'Backtesting Period', value: `${strat.backtest_start || 'N/A'} - ${strat.backtest_end || 'N/A'}` },
        { label: 'Max Open Trades', value: strat.max_open_trades || 'N/A' },
        { label: 'Total Trades', value: getVal('total_trades') },
        { label: 'Trades per active close day', value: dailyStats.daily_avg_trades ? dailyStats.daily_avg_trades.toFixed(2) : 'N/A' },
        { label: 'Starting Balance', value: stakeMoney(strat.starting_balance, strat.stake_currency) },
        { label: 'Final Balance', value: stakeMoney(strat.final_balance, strat.stake_currency) },
        { label: 'Absolute Profit', value: stakeMoney(getVal('profit_total_abs'), strat.stake_currency) },
        { label: 'Total Trade Volume', value: stakeMoney(strat.total_volume, strat.stake_currency) }
    ];

    renderTextMetrics(container, metrics);
}

function renderTradeStats(strat, comp, streaks, dailyStats) {
    const container = document.getElementById('tradeStats');

    const getVal = (key) => {
        const val = strat[key] ?? comp?.[key];
        return val !== undefined ? val : 'N/A';
    };

    const metrics = [
        { label: 'Wins / Draws / Losses', value: `${getVal('wins')} / ${getVal('draws') || 0} / ${getVal('losses')}` },
        { label: 'Avg Duration Winners', value: getVal('winner_holding_avg') || 'N/A' },
        { label: 'Avg Duration Losers', value: getVal('loser_holding_avg') || 'N/A' },
        { label: 'Avg Stake Amount', value: stakeMoney(strat.avg_stake_amount, strat.stake_currency) },
        { label: 'Max Consecutive Wins', value: strat.max_consecutive_wins ?? streaks.maxWinStreak ?? 'N/A' },
        { label: 'Max Consecutive Losses', value: strat.max_consecutive_losses ?? streaks.maxLossStreak ?? 'N/A' },
        { label: 'Profit per active close day', value: stakeMoney(dailyStats.daily_avg_profit, strat.stake_currency) }
    ];

    renderTextMetrics(container, metrics);
}

function formatReturnRatio(ratio) {
    return Number.isFinite(ratio) ? `${(ratio * 100).toFixed(2)}%` : 'N/A';
}

function renderBestWorstAnalysis(strat, chartData) {
    const container = document.getElementById('bestWorstAnalysis');

    // Find best and worst individual trades
    const trades = strat.trades || [];
    let bestTrade = 0;
    let worstTrade = 0;
    if (trades.length > 0) {
        bestTrade = Math.max(...trades.map(t => t.profit_ratio));
        worstTrade = Math.min(...trades.map(t => t.profit_ratio));
    }

    // Calculate drawdown duration
    let drawdownDuration = 'N/A';
    if (strat.drawdown_start && strat.drawdown_end) {
        const start = new Date(strat.drawdown_start);
        const end = new Date(strat.drawdown_end);
        const days = Math.floor((end - start) / (1000 * 60 * 60 * 24));
        drawdownDuration = `${days} days`;
    }

    const metrics = [
        { label: 'Best Pair', value: `${strat.best_pair?.key || 'N/A'} (${(strat.best_pair?.profit_total_pct || 0).toFixed(2)}%)` },
        { label: 'Worst Pair', value: `${strat.worst_pair?.key || 'N/A'} (${(strat.worst_pair?.profit_total_pct || 0).toFixed(2)}%)` },
        { label: 'Best Trade', value: `${(bestTrade * 100).toFixed(2)}%` },
        { label: 'Worst Trade', value: `${(worstTrade * 100).toFixed(2)}%` },
        { label: 'Best Day (sum of trade returns)', value: formatReturnRatio(strat.backtest_best_day) },
        { label: 'Worst Day (sum of trade returns)', value: formatReturnRatio(strat.backtest_worst_day) },
        { label: 'Best Day (realized portfolio)', value: formatReturnRatio(chartData?.best_day_ratio) },
        { label: 'Worst Day (realized portfolio)', value: formatReturnRatio(chartData?.worst_day_ratio) },
        { label: 'Days Win / Draw / Lose', value: `${strat.winning_days || 0} / ${strat.draw_days || 0} / ${strat.losing_days || 0}` },
        { label: 'Max Drawdown Duration', value: drawdownDuration }
    ];

    renderTextMetrics(container, metrics);
}

function renderTextMetrics(container, metrics) {
    container.replaceChildren();
    metrics.forEach(metric => {
        const item = appendTextElement(container, 'div', '', 'metric-item');
        appendTextElement(item, 'div', metric.label, 'metric-label');
        appendTextElement(item, 'div', metric.value, 'metric-value');
    });
}

function appendTableCell(row, value, className = '') {
    return appendTextElement(row, 'td', value, className);
}

function showEmptyTableRow(tbody, message, columnCount) {
    tbody.replaceChildren();
    const row = document.createElement('tr');
    const cell = appendTableCell(row, message);
    cell.colSpan = columnCount;
    tbody.appendChild(row);
}

function renderEntryExitReasons(strat, tagPerf, exitPerf) {
    // Entry Tags
    const entryTable = document.querySelector('#entryTags tbody');
    const entryTags = tagPerf || strat.enter_tag_performance || {};

    if (Object.keys(entryTags).length === 0) {
        showEmptyTableRow(entryTable, 'No entry tags data', 3);
    } else {
        entryTable.replaceChildren();
        Object.entries(entryTags).forEach(([tag, stats]) => {
            const row = document.createElement('tr');
            appendTableCell(row, tag || 'Default');
            appendTableCell(row, stats.count || 0);
            appendTableCell(
                row, `${((stats.avg_profit_pct || stats.profit_pct || 0) * 100).toFixed(2)}%`,
                stats.avg_profit_pct > 0 ? 'text-green' : 'text-red'
            );
            entryTable.appendChild(row);
        });
    }

    // Exit Reasons
    const exitTable = document.querySelector('#exitReasons tbody');
    const exitReasons = exitPerf || strat.exit_reason_summary || {};

    if (Object.keys(exitReasons).length === 0) {
        showEmptyTableRow(exitTable, 'No exit reasons data', 3);
    } else {
        exitTable.replaceChildren();
        Object.entries(exitReasons).forEach(([reason, stats]) => {
            const row = document.createElement('tr');
            appendTableCell(row, reason);
            appendTableCell(row, stats.count || stats.trades || 0);
            appendTableCell(
                row, `${((stats.avg_profit_pct || stats.profit_mean_pct || 0) * 100).toFixed(2)}%`,
                stats.avg_profit_pct > 0 ? 'text-green' : 'text-red'
            );
            exitTable.appendChild(row);
        });
    }
}

// ===== AI Analysis Tab Functionality =====

let chatSessionId = generateSessionId();
let analysisCompleted = false;
let currentAIAnalysis = null;
let activeAIRequest = null;

function presentAIAnalysis(analysis) {
    // A completed or database-loaded review replaces the introductory controls.
    // The Redo AI Analysis button lives inside aiContent and remains available.
    analysisCompleted = true;
    currentAIAnalysis = analysis;
    document.getElementById('aiInitial').style.display = 'none';
    document.getElementById('aiLoading').style.display = 'none';
    document.getElementById('aiError').style.display = 'none';
    document.getElementById('aiContent').style.display = 'block';
    hideRedoAIControls();
    renderAnalysis(analysis);
}

function appendTextElement(parent, tagName, text, className = '') {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    element.textContent = text == null ? '' : String(text);
    parent.appendChild(element);
    return element;
}

function allowedToken(value, allowed, fallback) {
    const token = String(value || '').toLowerCase();
    return allowed.includes(token) ? token : fallback;
}

async function checkAIReadiness() {
    const button = document.getElementById('runAIAnalysisButton');
    const message = document.getElementById('aiReadinessMessage');
    if (!button || !message) return;
    try {
        const response = await fetch('/api/analysis/readiness');
        const status = await response.json();
        button.disabled = !status.ready;
        message.textContent = status.ready
            ? ''
            : 'AI analysis is unavailable until the database migrations are applied.';
    } catch (error) {
        button.disabled = true;
        message.textContent = 'AI readiness could not be verified. Check the server status.';
    }
}

async function detectStoredAIAnalysis() {
    const backtestId = document.getElementById('resultId')?.value;
    if (!backtestId) return;
    const panel = document.getElementById('storedAIAnalysisPanel');
    const summary = document.getElementById('storedAIAnalysisSummary');
    try {
        const response = await fetch(`/api/analysis/backtest/${backtestId}/stored/status`, {
            cache: 'no-store'
        });
        const metadata = await response.json();
        if (!response.ok || !metadata.available) {
            panel.style.display = 'none';
            return;
        }
        const when = metadata.generated_at || metadata.stored_at;
        const dateText = when ? new Date(when).toLocaleString() : 'an earlier date';
        const identity = [metadata.provider, metadata.model].filter(Boolean).join(' / ') || 'an AI provider';
        const freshness = metadata.current
            ? 'It matches the current evidence and prompt.'
            : `It was created with older inputs (${(metadata.stale_reasons || []).join(', ') || 'provenance changed'}).`;
        summary.textContent = `A review generated ${dateText} by ${identity} is stored in SQLite. ${freshness} Loading it makes no AI request and costs nothing.`;
        panel.style.display = 'block';
    } catch (error) {
        panel.style.display = 'none';
        console.debug('Stored AI analysis detection failed', error);
    }
}

async function fetchStoredAIAnalysis() {
    const backtestId = document.getElementById('resultId')?.value;
    const button = document.getElementById('loadStoredAIAnalysisButton');
    const status = document.getElementById('storedAIAnalysisStatus');
    if (!backtestId || !button || !status) return;
    button.disabled = true;
    status.textContent = 'Loading the stored database record without contacting an AI provider...';
    try {
        const response = await fetch(
            `/api/analysis/backtest/${backtestId}/stored?include_stale=true`,
            {cache: 'no-store'}
        );
        const analysis = await response.json();
        if (!response.ok) throw new Error(analysis.error || 'Stored AI analysis could not be loaded');
        presentAIAnalysis(analysis);
    } catch (error) {
        status.textContent = error.message;
        button.disabled = false;
    }
}

document.addEventListener('DOMContentLoaded', async () => {
    await checkAIReadiness();
    await loadInitialAIModelChoices();
    await detectStoredAIAnalysis();
});

async function loadInitialAIModelChoices() {
    const input = document.getElementById('initialAIModel');
    const options = document.getElementById('initialAIModelOptions');
    const note = document.getElementById('initialAIProviderNote');
    if (!input || !options || !note) return;
    try {
        const response = await fetch('/api/analysis/config');
        const config = await response.json();
        if (!response.ok) throw new Error(config.error || 'Could not load AI configuration');
        const models = [
            config.requested_model,
            ...(config.model_choices || []),
            ...(config.fallback_models || [])
        ].filter(Boolean);
        options.replaceChildren();
        [...new Set(models)].forEach(model => {
            const option = document.createElement('option');
            option.value = model;
            options.appendChild(option);
        });
        input.value = config.requested_model || '';
        note.textContent = `Configured provider: ${config.provider}. This path uses exactly one model and no automatic fallbacks.`;
        const limits = config.limits || {};
        const fallbacks = (config.fallback_models || []).length
            ? config.fallback_models.join(' → ') : 'none';
        const usage = config.usage_today || {};
        const summary = document.getElementById('aiCostControlSummary');
        if (summary) {
            summary.textContent =
                `Provider/model: ${config.provider} / ${config.requested_model}. ` +
                `Fallback order: ${fallbacks}. Maximum output: ${Number(limits.max_output_tokens || 0).toLocaleString()} tokens. ` +
                `Hard timeout: ${limits.timeout_seconds || '?'} seconds. Today: ` +
                `${Number(usage.analyses_count || 0).toLocaleString()}/${Number(limits.daily_requests || 0).toLocaleString()} requests, ` +
                `${Number(usage.tokens_used || 0).toLocaleString()}/${Number(limits.daily_tokens || 0).toLocaleString()} tokens, ` +
                `$${Number(usage.cost_usd || 0).toFixed(4)}/$${Number(limits.daily_cost_usd || 0).toFixed(2)}.`;
        }
    } catch (error) {
        note.textContent = error.message;
    }
}

function runDefaultAIAnalysis() {
    const acknowledged = document.getElementById('defaultAIAcknowledgement')?.checked;
    const status = document.getElementById('aiReadinessMessage');
    if (!acknowledged) {
        if (status) status.textContent =
            'Confirm external processing, configured limits, and possible cost before continuing.';
        return;
    }
    if (status) status.textContent = '';
    runAIAnalysis({forceRefresh: true, acknowledgeExternalProcessing: true});
}

function runInitialAIAnalysisWithModel() {
    const model = document.getElementById('initialAIModel').value.trim();
    const acknowledged = document.getElementById('initialAIAcknowledgement').checked;
    const status = document.getElementById('initialAIModelStatus');
    if (!model) {
        status.textContent = 'Choose or enter a model identifier.';
        return;
    }
    if (!acknowledged) {
        status.textContent = 'Confirm external processing and possible model cost before continuing.';
        return;
    }
    status.textContent = '';
    runAIAnalysis({
        forceRefresh: true, model,
        acknowledgeExternalProcessing: true
    });
}

function generateSessionId() {
    return 'session_' + Date.now() + '_' + Math.random().toString(36).substr(2, 9);
}

// Load expert prompt for debug panel
async function loadExpertPrompt() {
    try {
        const response = await fetch('/api/analysis/expert-prompt');
        const data = await response.json();
        document.getElementById('debugPrompt').textContent = data.prompt;
    } catch (error) {
        document.getElementById('debugPrompt').textContent = 'Error loading prompt: ' + error.message;
    }
}

// Toggle debug panel
function toggleDebugPanel(triggerEvent) {
    const panel = document.getElementById('debugPanel');
    const btn = triggerEvent?.currentTarget || triggerEvent?.target || null;
    if (!panel) return;
    if (panel.style.display === 'none') {
        panel.style.display = 'block';
        if (btn) btn.textContent = 'Hide Debug Info';
        loadExpertPrompt();
    } else {
        panel.style.display = 'none';
        if (btn) btn.textContent = 'Show Debug Info';
    }
}

function addTransactionEvent(message) {
    const list = document.getElementById('aiTransactionEvents');
    if (!list) return;
    const item = document.createElement('li');
    item.textContent = `${new Date().toLocaleTimeString()} — ${message}`;
    list.appendChild(item);
}

async function prepareTransactionPreview(backtestId, model = '') {
    const panel = document.getElementById('aiTransactionPanel');
    panel.style.display = 'block';
    document.getElementById('aiTransactionEvents').replaceChildren();
    document.getElementById('aiTransactionSystem').textContent = 'Preparing...';
    document.getElementById('aiTransactionUser').textContent = 'Preparing...';
    document.getElementById('aiTransactionResponse').textContent = 'Waiting for response...';
    addTransactionEvent('Building deterministic evidence and archived strategy context.');
    const query = model ? `?model=${encodeURIComponent(model)}` : '';
    const response = await fetch(`/api/analysis/backtest/${backtestId}/request-preview${query}`);
    const preview = await response.json();
    if (!response.ok) throw new Error(preview.error || 'Could not prepare AI request preview');
    document.getElementById('aiTransactionSystem').textContent = preview.system_message;
    document.getElementById('aiTransactionUser').textContent = JSON.stringify(preview.user_message, null, 2);
    addTransactionEvent(
        `Prepared ${preview.available_evidence_facts}/${preview.evidence_facts} available facts for ` +
        `${preview.provider}/${preview.requested_model}.`
    );
    if ((preview.fallback_models || []).length) {
        addTransactionEvent(`Fallback order: ${preview.fallback_models.join(' → ')}.`);
    }
    const limits = preview.limits || {};
    addTransactionEvent(
        `Cost controls: maximum ${Number(limits.max_output_tokens || 0).toLocaleString()} output ` +
        `tokens; ${limits.timeout_seconds || '?'} second end-to-end timeout.`
    );
    addTransactionEvent(preview.notice);
}

function newAIRequestId() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return window.crypto.randomUUID();
    }
    return `req_${Date.now()}_${Math.random().toString(36).slice(2, 14)}`;
}

async function cancelAIAnalysis(options = {}) {
    const active = activeAIRequest;
    if (!active || active.cancelRequested) return;
    active.cancelRequested = true;
    const status = document.getElementById('aiRequestStatus');
    const button = document.getElementById('cancelAIAnalysisButton');
    if (button) button.disabled = true;
    if (status) status.textContent = 'Cancellation requested; closing the provider connection...';
    addTransactionEvent('Operator requested cancellation. No retry or fallback will be started.');
    try {
        const response = await fetch(
            `/api/analysis/backtest/${active.backtestId}/cancel`,
            {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({request_id: active.requestId}),
                keepalive: options.keepalive === true
            }
        );
        const result = await response.json().catch(() => ({}));
        active.cancelStatus = result.status || 'cancellation_not_confirmed';
        active.providerCancellationConfirmed = result.provider_cancellation_confirmed === true;
        if (['completed', 'failed', 'timed_out'].includes(active.cancelStatus)) {
            active.cancelRequested = false;
            if (status) status.textContent = active.cancelStatus === 'completed'
                ? 'Completed before cancellation could be applied.'
                : `${active.cancelStatus.replace('_', ' ')} before cancellation could be applied.`;
            return;
        }
        if (status) status.textContent = active.providerCancellationConfirmed
            ? 'Cancelled by operator; provider connection closed.'
            : 'Cancelled locally; provider cancellation was not confirmed.';
    } catch (_error) {
        active.cancelStatus = 'cancellation_not_confirmed';
        if (status) status.textContent =
            'Stopped waiting locally; provider cancellation could not be confirmed.';
    } finally {
        if (active.cancelRequested) active.controller.abort();
    }
}

if (typeof window !== 'undefined' && window.addEventListener) {
    window.addEventListener('pagehide', () => {
        if (activeAIRequest && !activeAIRequest.cancelRequested) {
            cancelAIAnalysis({keepalive: true});
        }
    });
}

// Run AI Analysis (manual trigger)
async function runAIAnalysis(options = {}) {
    const backtest_id = document.getElementById('resultId').value;
    const forceRefresh = options.forceRefresh === true;
    const selectedModel = String(options.model || '').trim();

    if (activeAIRequest) {
        const status = document.getElementById('aiRequestStatus');
        if (status) status.textContent = 'An AI analysis is already active for this result.';
        return;
    }
    if (!forceRefresh || options.acknowledgeExternalProcessing !== true) {
        showAnalysisError('An explicit Run/Redo action and external-processing confirmation are required.');
        return;
    }
    const requestId = newAIRequestId();
    const controller = new AbortController();
    activeAIRequest = {
        requestId, backtestId: backtest_id, controller,
        cancelRequested: false, cancelStatus: null,
        providerCancellationConfirmed: false
    };
    const requestStatus = document.getElementById('aiRequestStatus');
    const cancelButton = document.getElementById('cancelAIAnalysisButton');
    if (requestStatus) requestStatus.textContent = `Active request: ${requestId}`;
    if (cancelButton) cancelButton.disabled = false;

    // Introductory load/run controls are irrelevant once an explicit request starts.
    document.getElementById('aiInitial').style.display = 'none';
    document.getElementById('aiLoading').style.display = 'block';
    if (!forceRefresh) document.getElementById('aiContent').style.display = 'none';
    document.getElementById('aiError').style.display = 'none';

    // Clear debug logs
    document.getElementById('debugRequest').textContent = 'Sending request...';
    document.getElementById('debugResponse').textContent = 'Waiting for response...';
    document.getElementById('debugError').textContent = 'No errors';

    addLoadingMessage('Fetching backtest data...');

    try {
        await prepareTransactionPreview(backtest_id, selectedModel);

        // Prepare request data
        const requestData = {
            backtest_id: backtest_id,
            timestamp: new Date().toISOString(),
            force_refresh: forceRefresh,
            model: selectedModel || null,
            request_id: requestId
        };

        // Log request
        document.getElementById('debugRequest').textContent = JSON.stringify(requestData, null, 2);

        addLoadingMessage('Sending to AI expert system...');
        addTransactionEvent('Sending the displayed messages to the configured provider.');

        const response = await fetch(`/api/analysis/backtest/${backtest_id}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                force_refresh: true,
                model: selectedModel,
                acknowledge_external_processing: true,
                request_id: requestId
            }),
            signal: controller.signal
        });

        addLoadingMessage('Receiving AI response...');

        if (!response.ok) {
            const errorData = await response.json().catch(() => ({ error: 'Unknown error' }));
            const requestError = new Error(
                errorData.error || `HTTP ${response.status}: ${response.statusText}`
            );
            requestError.requestStatus = errorData.status;
            requestError.providerCancellationConfirmed =
                errorData.provider_cancellation_confirmed === true;
            throw requestError;
        }

        const analysis = await response.json();

        // Log full response
        document.getElementById('debugResponse').textContent = JSON.stringify(analysis, null, 2);
        document.getElementById('aiTransactionResponse').textContent = JSON.stringify(analysis, null, 2);
        addTransactionEvent(
            `Validated response received from ${analysis.provider}/${analysis.model_used} ` +
            `(${analysis.tokens_used} tokens).`
        );
        if (requestStatus) requestStatus.textContent = 'Completed.';

        addLoadingMessage('Processing results...');

        // Hide loading, show content
        setTimeout(() => {
            presentAIAnalysis(analysis);
        }, 500);

    } catch (error) {
        console.error('AI Analysis failed:', error);
        const cancelled = activeAIRequest?.cancelRequested || error.name === 'AbortError' ||
            error.requestStatus === 'cancelled';
        if (cancelled) {
            const confirmed = activeAIRequest?.providerCancellationConfirmed ||
                error.providerCancellationConfirmed === true;
            const message = confirmed
                ? 'AI analysis cancelled by operator. The provider connection was closed; tokens already processed may still be charged.'
                : 'AI analysis cancelled by operator. Provider cancellation was not confirmed; tokens already processed may still be charged.';
            document.getElementById('aiLoading').style.display = 'none';
            if (currentAIAnalysis) {
                document.getElementById('aiContent').style.display = 'block';
            } else {
                document.getElementById('aiInitial').style.display = 'block';
            }
            if (requestStatus) requestStatus.textContent = message;
            document.getElementById('aiTransactionResponse').textContent = message;
            addTransactionEvent(message);
            return;
        }
        let displayMessage = error.message;
        if (error instanceof TypeError && error.message === 'Failed to fetch') {
            try {
                const health = await fetch('/healthz', {cache: 'no-store'});
                displayMessage = health.ok
                    ? 'The analysis connection ended before the server returned a response. The server is reachable again; the provider request may have timed out or the web process may have restarted. The stored analysis was not replaced.'
                    : 'The analysis connection ended and the server health check failed. Check whether the StratScorer web process is still running.';
            } catch (_healthError) {
                displayMessage = 'The analysis connection ended and StratScorer is currently unreachable. Restart or inspect the web process; the stored analysis was not replaced.';
            }
        }
        const transactionResponse = document.getElementById('aiTransactionResponse');
        if (transactionResponse) transactionResponse.textContent = `Request failed: ${displayMessage}`;
        addTransactionEvent(`Request failed: ${displayMessage}`);
        if (requestStatus) {
            requestStatus.textContent = error.requestStatus === 'timed_out'
                ? `Timed out: ${displayMessage}` : `Failed: ${displayMessage}`;
        }

        // Log error
        const errorLog = {
            message: displayMessage,
            stack: error.stack,
            timestamp: new Date().toISOString()
        };
        document.getElementById('debugError').textContent = JSON.stringify(errorLog, null, 2);

        if (forceRefresh && currentAIAnalysis) {
            document.getElementById('aiLoading').style.display = 'none';
            document.getElementById('aiContent').style.display = 'block';
            document.getElementById('redoAIControls').style.display = 'block';
            document.getElementById('redoAIStatus').textContent = displayMessage;
        } else {
            showAnalysisError(displayMessage);
        }
    } finally {
        if (activeAIRequest?.requestId === requestId) activeAIRequest = null;
    }
}

async function showRedoAIControls() {
    const controls = document.getElementById('redoAIControls');
    const input = document.getElementById('redoAIModel');
    const options = document.getElementById('redoAIModelOptions');
    const note = document.getElementById('redoAIProviderNote');
    const status = document.getElementById('redoAIStatus');
    controls.style.display = 'block';
    status.textContent = 'Loading configured model choices...';
    try {
        const response = await fetch('/api/analysis/config');
        const config = await response.json();
        if (!response.ok) throw new Error(config.error || 'Could not load AI configuration');
        const storedRequested = currentAIAnalysis?.cache_provenance?.model?.requested_model;
        const models = [
            storedRequested, currentAIAnalysis?.model_used,
            config.requested_model,
            ...(config.model_choices || []),
            ...(config.fallback_models || [])
        ].filter(Boolean);
        options.replaceChildren();
        [...new Set(models)].forEach(model => {
            const option = document.createElement('option');
            option.value = model;
            options.appendChild(option);
        });
        input.value = storedRequested || config.requested_model || currentAIAnalysis?.model_used || '';
        note.textContent = `Configured provider: ${config.provider}. You may select a listed model or enter another valid model ID for this provider.`;
        status.textContent = '';
    } catch (error) {
        status.textContent = error.message;
    }
}

function hideRedoAIControls() {
    const controls = document.getElementById('redoAIControls');
    if (controls) controls.style.display = 'none';
    const acknowledgement = document.getElementById('redoAIAcknowledgement');
    if (acknowledgement) acknowledgement.checked = false;
}

function redoAIAnalysis() {
    const model = document.getElementById('redoAIModel').value.trim();
    const acknowledged = document.getElementById('redoAIAcknowledgement').checked;
    const status = document.getElementById('redoAIStatus');
    if (!model) {
        status.textContent = 'Choose or enter a model identifier.';
        return;
    }
    if (!acknowledged) {
        status.textContent = 'Confirm external processing and possible model cost before continuing.';
        return;
    }
    status.textContent = 'Generating replacement analysis; the stored result remains available until validation succeeds.';
    runAIAnalysis({
        forceRefresh: true, model,
        acknowledgeExternalProcessing: true
    });
}

function addLoadingMessage(message) {
    const messagesDiv = document.getElementById('loadingMessages');
    const msgDiv = document.createElement('div');
    msgDiv.className = 'loading-message';
    msgDiv.textContent = message;
    messagesDiv.appendChild(msgDiv);

    // Keep only last 5 messages
    const messages = messagesDiv.querySelectorAll('.loading-message');
    if (messages.length > 5) {
        messages[0].remove();
    }
}

// Legacy function for compatibility
async function loadAIAnalysis() {
    if (!analysisCompleted) {
        runAIAnalysis();
    }
}

function renderAnalysis(analysis) {
    currentAIAnalysis = analysis;
    const storedNotice = document.getElementById('loadedStoredAnalysisNotice');
    const stored = analysis.stored_analysis;
    if (storedNotice && stored && stored.available) {
        storedNotice.textContent = stored.current
            ? 'Loaded from the StratScorer database without contacting an AI provider.'
            : `Loaded an older stored analysis without contacting an AI provider. It may not include current ${(stored.stale_reasons || []).join(', ') || 'evidence or prompt changes'}. Use Redo AI Analysis only when you intentionally want a paid replacement.`;
        storedNotice.classList.toggle('stale', !stored.current);
        storedNotice.style.display = 'block';
    } else if (storedNotice) {
        storedNotice.style.display = 'none';
        storedNotice.classList.remove('stale');
    }
    if (typeof analysis.narrative === 'string') {
        renderNarrativeMarkdown(
            document.getElementById('aiNarrativeContent'), analysis.narrative
        );
        document.getElementById('modelUsed').textContent = analysis.model_used || '-';
        document.getElementById('providerUsed').textContent = analysis.provider || '-';
        document.getElementById('tokensUsed').textContent = Number(
            analysis.tokens_used || 0
        ).toLocaleString();
        document.getElementById('costUsd').textContent = analysis.cost_usd == null
            ? 'unknown' : Number(analysis.cost_usd).toFixed(4);
        document.getElementById('generatedAt').textContent = analysis.generated_at
            ? new Date(analysis.generated_at).toLocaleString() : '-';
        renderNarrativeVerification(analysis.narrative_verification);
        return;
    }
    const facts = new Map(((analysis.evidence_packet || {}).facts || []).map(fact => [fact.id, fact]));
    const statementText = value => (value && typeof value === 'object') ? value.text : String(value || '');
    const addCitations = (parent, citations) => {
        const wrap = appendTextElement(parent, 'div', '', 'evidence-citations');
        (citations || []).forEach(id => {
            const fact = facts.get(id);
            const value = fact && fact.available ? `${fact.value}${fact.unit ? ` ${fact.unit}` : ''}` : 'unavailable';
            appendTextElement(wrap, 'span', `${id}: ${value}`, 'evidence-citation');
        });
    };
    const warningsCard = document.getElementById('analysisWarningsCard');
    const warningsList = document.getElementById('analysisWarningsList');
    warningsList.replaceChildren();
    const analysisWarnings = analysis.analysis_warnings || [];
    analysisWarnings.forEach(item => appendTextElement(warningsList, 'li', item));
    warningsCard.style.display = analysisWarnings.length ? 'block' : 'none';
    // Overall Verdict
    const verdict = document.getElementById('verdictText');
    verdict.replaceChildren();
    appendTextElement(verdict, 'p', statementText(analysis.overall_verdict));
    addCitations(verdict, analysis.overall_verdict.citations);
    const scoreFact = facts.get('score.performance');
    document.getElementById('perfScore').textContent = scoreFact && scoreFact.available
        ? Number(scoreFact.value).toFixed(1) : 'Unavailable';

    const riskBadge = document.getElementById('riskRating');
    const riskRating = allowedToken(
        analysis.risk_rating, ['unknown', 'low', 'medium', 'high', 'critical'], 'unknown'
    );
    riskBadge.textContent = riskRating.toUpperCase();
    riskBadge.className = `risk-badge risk-${riskRating}`;

    const tradability = document.getElementById('tradability');
    tradability.replaceChildren();
    appendTextElement(tradability, 'p', statementText(analysis.tradability_assessment));
    addCitations(tradability, analysis.tradability_assessment.citations);

    const classification = analysis.strategy_classification || {};
    document.getElementById('strategyFamily').textContent = String(
        classification.primary_family || 'unclassified'
    ).replaceAll('_', ' ');
    document.getElementById('familyConfidence').textContent =
        `(${classification.confidence_label || 'low'} evidence confidence)`;
    document.getElementById('strategySubfamily').textContent = classification.subfamily
        ? `Subfamily: ${classification.subfamily}` : '';
    document.getElementById('familyRationale').textContent =
        classification.rationale || 'No family rationale was produced.';
    const familyEvidence = document.getElementById('familyEvidence');
    familyEvidence.replaceChildren();
    (classification.citations || []).forEach(id => appendTextElement(familyEvidence, 'li', id));

    const activityAssessment = document.getElementById('tradingActivityAssessment');
    activityAssessment.replaceChildren();
    if (analysis.trading_activity_assessment) {
        appendTextElement(
            activityAssessment, 'p', statementText(analysis.trading_activity_assessment)
        );
        addCitations(activityAssessment, analysis.trading_activity_assessment.citations);
    } else {
        appendTextElement(activityAssessment, 'p', 'No trading activity assessment was produced.');
    }

    // Strengths
    const strengthsList = document.getElementById('strengthsList');
    strengthsList.replaceChildren();
    analysis.strengths.forEach(strength => {
        const div = document.createElement('div');
        div.className = 'insight-item strength-item';
        const header = appendTextElement(div, 'div', '', 'insight-header');
        appendTextElement(header, 'strong', strength.aspect);
        appendTextElement(
            header, 'span', 'AI interpretation', 'confidence-badge'
        );
        addCitations(div, strength.citations);
        strengthsList.appendChild(div);
    });

    // Weaknesses
    const weaknessesList = document.getElementById('weaknessesList');
    weaknessesList.replaceChildren();
    analysis.weaknesses.forEach(weakness => {
        const div = document.createElement('div');
        div.className = 'insight-item weakness-item';
        const header = appendTextElement(div, 'div', '', 'insight-header');
        appendTextElement(header, 'strong', weakness.aspect);
        appendTextElement(
            header, 'span', 'AI interpretation', 'confidence-badge'
        );
        addCitations(div, weakness.citations);
        weaknessesList.appendChild(div);
    });

    // Recommendations
    const recList = document.getElementById('recommendationsList');
    recList.replaceChildren();

    const priorityOrder = ['critical', 'high', 'medium', 'low'];
    const sortedRecs = [...analysis.recommendations].sort((a, b) =>
        priorityOrder.indexOf(a.priority) - priorityOrder.indexOf(b.priority)
    );

    sortedRecs.forEach(rec => {
        const priority = allowedToken(rec.priority, priorityOrder, 'low');
        const category = allowedToken(
            rec.category,
            ['testing', 'optimization', 'risk', 'feature', 'deployment', 'monitoring'],
            'testing'
        );
        const div = document.createElement('div');
        div.className = `recommendation-item priority-${priority}`;
        const header = appendTextElement(div, 'div', '', 'rec-header');
        appendTextElement(header, 'span', category.toUpperCase(), 'rec-category');
        appendTextElement(header, 'span', priority, `rec-priority priority-badge-${priority}`);
        appendTextElement(div, 'h5', rec.action);
        appendTextElement(div, 'p', rec.rationale);
        addCitations(div, rec.citations);
        recList.appendChild(div);
    });

    // Key Metrics Analysis
    const metricsDiv = document.getElementById('metricsAnalysis');
    metricsDiv.replaceChildren();

    analysis.key_metrics_analysis.forEach(metric => {
        const card = document.createElement('div');
        card.className = 'metric-analysis-card';
        const metricFact = facts.get(metric.evidence_id);
        const metricValue = metricFact && metricFact.available
            ? `${metricFact.value}${metricFact.unit ? ` ${metricFact.unit}` : ''}` : 'Unavailable';
        appendTextElement(card, 'h5', `${metric.metric_name}: ${metricValue}`);
        appendTextElement(card, 'p', metric.interpretation, 'metric-interpretation');
        for (const [items, className, label] of [
            [metric.red_flags, 'metric-flags', '🚩 Red Flags:'],
            [metric.strengths, 'metric-strengths', '✅ Strengths:']
        ]) {
            if (!items || items.length === 0) continue;
            const section = appendTextElement(card, 'div', '', className);
            appendTextElement(section, 'strong', label);
            const list = appendTextElement(section, 'ul', '');
            items.forEach(item => appendTextElement(list, 'li', item));
        }
        addCitations(card, metric.citations);
        metricsDiv.appendChild(card);
    });

    // Trading Implications
    document.getElementById('optimalConditions').textContent = statementText(analysis.optimal_market_conditions);
    document.getElementById('positionSizing').textContent = statementText(analysis.position_sizing_notes);
    document.getElementById('monitoring').textContent = statementText(analysis.monitoring_requirements);

    const riskFactorsList = document.getElementById('riskFactorsList');
    riskFactorsList.replaceChildren();
    analysis.risk_factors.forEach(factor => {
        const li = document.createElement('li');
        li.textContent = statementText(factor);
        riskFactorsList.appendChild(li);
    });

    // Robustness Insights (if available)
    if (analysis.robustness_insights) {
        const robustnessSection = document.getElementById('robustnessSection');
        robustnessSection.style.display = 'block';

        const insights = analysis.robustness_insights;

        // Consistency Rating
        const ratingElement = document.getElementById('consistencyRating');
        ratingElement.textContent = insights.consistency_rating.toUpperCase();
        ratingElement.className = `consistency-badge consistency-${insights.consistency_rating}`;

        // Test Interpretations
        document.getElementById('timeSlicingInterpretation').textContent = insights.time_slicing_interpretation;
        document.getElementById('monteCarloInterpretation').textContent = insights.monte_carlo_interpretation;
        document.getElementById('rollingReturnsInterpretation').textContent = insights.rolling_returns_interpretation;

        // Red Flags
        if (insights.red_flags && insights.red_flags.length > 0) {
            const redFlagsSection = document.getElementById('robustnessRedFlags');
            redFlagsSection.style.display = 'block';
            const redFlagsList = document.getElementById('robustnessRedFlagsList');
            redFlagsList.replaceChildren();
            insights.red_flags.forEach(flag => {
                const li = document.createElement('li');
                li.textContent = flag;
                redFlagsList.appendChild(li);
            });
        }

        // Recommendations
        if (insights.recommendations && insights.recommendations.length > 0) {
            const recsSection = document.getElementById('robustnessRecommendations');
            recsSection.style.display = 'block';
            const recsList = document.getElementById('robustnessRecommendationsList');
            recsList.replaceChildren();
            insights.recommendations.forEach(rec => {
                const li = document.createElement('li');
                li.textContent = rec;
                recsList.appendChild(li);
            });
        }
    } else {
        // Hide robustness section if no data available
        document.getElementById('robustnessSection').style.display = 'none';
    }

    // Metadata
    document.getElementById('modelUsed').textContent = analysis.model_used;
    document.getElementById('providerUsed').textContent = analysis.provider;
    document.getElementById('tokensUsed').textContent = analysis.tokens_used.toLocaleString();
    document.getElementById('costUsd').textContent = analysis.cost_usd == null
        ? 'unknown' : Number(analysis.cost_usd).toFixed(4);
    document.getElementById('generatedAt').textContent = new Date(analysis.generated_at).toLocaleString();

    // Blog Post (AI-generated narrative summary)
    if (analysis.blog_post) {
        const blogPostSection = document.getElementById('blogPostSection');
        const blogPostContent = document.getElementById('blogPostContent');

        const paragraphs = statementText(analysis.blog_post).split(/\n\s*\n/).filter(p => p.trim());
        blogPostContent.replaceChildren();
        appendTextElement(
            blogPostContent, 'h4', `${analysis.strategy_name || 'Strategy'}: Backtest Strategy Review`
        );
        paragraphs.forEach(paragraph => appendTextElement(blogPostContent, 'p', paragraph.trim()));
        addCitations(blogPostContent, analysis.blog_post.citations);

        blogPostSection.style.display = 'block';
    }
}

function renderNarrativeVerification(verification) {
    const card = document.getElementById('narrativeVerificationCard');
    const summary = document.getElementById('narrativeVerificationSummary');
    const warnings = document.getElementById('narrativeVerificationWarnings');
    if (!card || !summary || !warnings) return;

    warnings.replaceChildren();
    if (!verification || typeof verification !== 'object') {
        card.style.display = 'none';
        return;
    }
    const items = Array.isArray(verification.warnings) ? verification.warnings : [];
    summary.textContent = verification.summary || 'Narrative verification completed.';
    items.forEach(item => {
        const text = item && typeof item === 'object' ? item.message : String(item || '');
        if (text) appendTextElement(warnings, 'li', text);
    });
    warnings.style.display = items.length ? 'block' : 'none';
    card.className = items.length
        ? 'narrative-verification-card has-verification-notes'
        : 'narrative-verification-card';
    card.style.display = 'block';
}

function appendInlineMarkdown(parent, value) {
    // A deliberately small Markdown subset built with DOM nodes. Provider HTML is never parsed.
    const text = String(value || '');
    const tokenPattern = /(~~[^~\n]+~~|\*\*[^*\n]+\*\*|__[^_\n]+__|`[^`\n]+`|\*[^*\n]+\*|_[^_\n]+_|\[[^\]\n]+\]\([^\s)]+\))/g;
    let cursor = 0;
    for (const match of text.matchAll(tokenPattern)) {
        if (match.index > cursor) {
            parent.appendChild(document.createTextNode(text.slice(cursor, match.index)));
        }
        const token = match[0];
        let element;
        let content;
        if (token.startsWith('~~')) {
            element = document.createElement('s');
            content = token.slice(2, -2);
        } else if (token.startsWith('**') || token.startsWith('__')) {
            element = document.createElement('strong');
            content = token.slice(2, -2);
        } else if (token.startsWith('`')) {
            element = document.createElement('code');
            content = token.slice(1, -1);
        } else if (token.startsWith('[')) {
            const parts = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
            content = parts[1];
            if (/^https?:\/\//i.test(parts[2])) {
                element = document.createElement('a');
                element.href = parts[2];
                element.target = '_blank';
                element.rel = 'noopener noreferrer';
            } else {
                element = document.createElement('span');
            }
        } else {
            element = document.createElement('em');
            content = token.slice(1, -1);
        }
        element.textContent = content;
        parent.appendChild(element);
        cursor = match.index + token.length;
    }
    if (cursor < text.length) parent.appendChild(document.createTextNode(text.slice(cursor)));
}

function renderNarrativeMarkdown(container, markdown, headingOffset = 2) {
    // Render common Markdown for readability while retaining the untouched source for copying.
    container.replaceChildren();
    const lines = String(markdown || '').replace(/\r\n?/g, '\n').split('\n');
    let activeList = null;
    let activeListType = null;
    let paragraphLines = [];
    let codeLines = null;

    const flushList = () => { activeList = null; activeListType = null; };
    const flushParagraph = () => {
        if (!paragraphLines.length) return;
        const paragraph = document.createElement('p');
        appendInlineMarkdown(paragraph, paragraphLines.join(' '));
        container.appendChild(paragraph);
        paragraphLines = [];
    };
    const flushCode = () => {
        if (codeLines === null) return;
        const pre = document.createElement('pre');
        const code = document.createElement('code');
        code.textContent = codeLines.join('\n');
        pre.appendChild(code);
        container.appendChild(pre);
        codeLines = null;
    };
    const tableCells = line => line.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());
    const tableDivider = line => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);

    for (let index = 0; index < lines.length; index += 1) {
        const rawLine = lines[index];
        const line = rawLine.trim();
        if (codeLines !== null) {
            if (/^```/.test(line)) flushCode();
            else codeLines.push(rawLine);
            continue;
        }
        if (/^```/.test(line)) {
            flushParagraph(); flushList();
            codeLines = [];
            continue;
        }
        if (!line) {
            flushParagraph(); flushList();
            continue;
        }
        if (line.includes('|') && index + 1 < lines.length && tableDivider(lines[index + 1])) {
            flushParagraph(); flushList();
            const table = document.createElement('table');
            const head = document.createElement('thead');
            const headRow = document.createElement('tr');
            tableCells(line).forEach(value => {
                const cell = document.createElement('th');
                appendInlineMarkdown(cell, value);
                headRow.appendChild(cell);
            });
            head.appendChild(headRow);
            table.appendChild(head);
            const body = document.createElement('tbody');
            index += 2;
            while (index < lines.length && lines[index].trim() && lines[index].includes('|')) {
                const row = document.createElement('tr');
                tableCells(lines[index]).forEach(value => {
                    const cell = document.createElement('td');
                    appendInlineMarkdown(cell, value);
                    row.appendChild(cell);
                });
                body.appendChild(row);
                index += 1;
            }
            index -= 1;
            table.appendChild(body);
            container.appendChild(table);
            continue;
        }
        const heading = line.match(/^(#{1,6})\s+(.+)$/);
        if (heading) {
            flushParagraph(); flushList();
            const level = Math.max(1, Math.min(6, heading[1].length + headingOffset));
            const element = document.createElement(`h${level}`);
            appendInlineMarkdown(element, heading[2].replace(/\s+#+$/, ''));
            container.appendChild(element);
            continue;
        }
        if (/^([-*_])(?:\s*\1){2,}$/.test(line)) {
            flushParagraph(); flushList();
            container.appendChild(document.createElement('hr'));
            continue;
        }
        const bullet = line.match(/^[-*+]\s+(.+)$/);
        const numbered = line.match(/^\d+[.)]\s+(.+)$/);
        if (bullet || numbered) {
            flushParagraph();
            const type = numbered ? 'ol' : 'ul';
            if (!activeList || activeListType !== type) {
                activeList = document.createElement(type);
                container.appendChild(activeList);
                activeListType = type;
            }
            const item = document.createElement('li');
            appendInlineMarkdown(item, (bullet || numbered)[1]);
            activeList.appendChild(item);
            continue;
        }
        if (line.startsWith('>')) {
            flushParagraph(); flushList();
            const quote = document.createElement('blockquote');
            appendInlineMarkdown(quote, line.replace(/^>\s?/, ''));
            container.appendChild(quote);
            continue;
        }
        flushList();
        paragraphLines.push(line);
    }
    flushParagraph();
    flushCode();
}

async function copyAIReview(event) {
    const button = event && event.currentTarget;
    const review = currentAIAnalysis && currentAIAnalysis.narrative;
    if (!review) return;
    try {
        await navigator.clipboard.writeText(review);
        if (button) button.textContent = '✓ Review Copied';
    } catch (error) {
        // Older/insecure browser contexts may not expose Clipboard API.
        const area = document.createElement('textarea');
        area.value = review;
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.appendChild(area);
        area.select();
        const copied = document.execCommand('copy');
        area.remove();
        if (!copied) throw error;
        if (button) button.textContent = '✓ Review Copied';
    }
    if (button) setTimeout(() => { button.textContent = '📋 Copy Full Review'; }, 2000);
}

async function sendChatMessage() {
    const input = document.getElementById('chatInput');
    const message = input.value.trim();

    if (!message) return;

    // Add user message to chat
    addChatMessage('user', message);
    input.value = '';

    // Show typing indicator
    const typingId = addChatMessage('assistant', '...', true);

    try {
        const backtest_id = document.getElementById('resultId').value;

        const response = await fetch(`/api/analysis/${backtest_id}/chat`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message: message,
                session_id: chatSessionId
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || `HTTP ${response.status}: ${response.statusText}`);
        }

        // Remove typing indicator
        document.getElementById(typingId).remove();

        // Add assistant response
        const citationText = (data.citations || []).length
            ? `\n\nEvidence: ${(data.citations || []).join(', ')}` : '';
        addChatMessage('assistant', data.response + citationText);

    } catch (error) {
        document.getElementById(typingId).remove();
        addChatMessage('assistant', 'Sorry, I encountered an error. Please try again.', false, false);
        console.error('Chat error:', error);
    }
}

async function copyChatResponse(button, content) {
    const originalLabel = button.textContent;
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(content);
        } else {
            const area = document.createElement('textarea');
            area.value = content;
            area.setAttribute('readonly', '');
            area.style.position = 'fixed';
            area.style.opacity = '0';
            document.body.appendChild(area);
            area.select();
            const copied = document.execCommand('copy');
            area.remove();
            if (!copied) throw new Error('Browser rejected the clipboard operation');
        }
        button.textContent = '✓ Copied';
        button.classList.add('copied');
    } catch (error) {
        console.error('Failed to copy chat response:', error);
        button.textContent = 'Copy failed';
    }
    setTimeout(() => {
        button.textContent = originalLabel;
        button.classList.remove('copied');
    }, 2000);
}

function addChatMessage(role, content, isTyping = false, allowCopy = true) {
    const chatHistory = document.getElementById('chatHistory');
    const msgId = 'msg_' + Date.now();

    const div = document.createElement('div');
    div.id = msgId;
    const safeRole = allowedToken(role, ['user', 'assistant'], 'assistant');
    div.className = `chat-message ${safeRole}-message ${isTyping ? 'typing' : ''}`;
    const messageContent = appendTextElement(div, 'div', '', 'message-content');
    if (safeRole === 'assistant' && !isTyping) {
        messageContent.classList.add('chat-markdown');
        renderNarrativeMarkdown(messageContent, content);
    } else {
        messageContent.textContent = content;
    }
    const footer = appendTextElement(div, 'div', '', 'message-footer');
    appendTextElement(footer, 'div', new Date().toLocaleTimeString(), 'message-time');
    if (safeRole === 'assistant' && !isTyping && allowCopy) {
        const copyButton = appendTextElement(footer, 'button', 'Copy', 'chat-copy-button');
        copyButton.type = 'button';
        copyButton.title = 'Copy raw Markdown response';
        copyButton.ariaLabel = 'Copy AI response';
        copyButton.addEventListener('click', () => copyChatResponse(copyButton, content));
    }

    chatHistory.appendChild(div);
    chatHistory.scrollTop = chatHistory.scrollHeight;

    return msgId;
}

function showAnalysisError(message) {
    document.getElementById('aiLoading').style.display = 'none';
    document.getElementById('aiContent').style.display = 'none';
    document.getElementById('aiInitial').style.display = 'none';
    document.getElementById('aiError').style.display = 'block';

    // Show detailed error message
    const errorMessageEl = document.querySelector('.error-message');
    errorMessageEl.replaceChildren();
    appendTextElement(errorMessageEl, 'strong', 'Error:');
    errorMessageEl.appendChild(document.createTextNode(` ${message}`));
    appendTextElement(errorMessageEl, 'p',
        'Troubleshooting: check Debug Info, verify the configured API key, and review browser and server logs.'
    );
    const debugButton = appendTextElement(errorMessageEl, 'button', 'Show Debug Info', 'btn-toggle-debug');
    debugButton.type = 'button';
    debugButton.addEventListener('click', toggleDebugPanel);
}

function retryAnalysis() {
    // Show initial screen again
    document.getElementById('aiError').style.display = 'none';
    document.getElementById('aiInitial').style.display = 'block';
    analysisCompleted = false;
}

// Update switchReportTab - NO auto-trigger
const originalSwitchTab = window.switchReportTab;
window.switchReportTab = function (tabName) {
    // Call original function
    if (originalSwitchTab) {
        originalSwitchTab(tabName);
    }

    // AI is strictly operator-triggered. Opening the tab never calls a model.
    if (tabName === 'ai') {
        document.getElementById('aiInitial').style.display = analysisCompleted ? 'none' : 'block';
    }
    if (tabName === 'notes' && !window.personalNoteLoaded) {
        loadPersonalNote();
    }
};

// ===== Personal Backtest Notes =====

function setNoteStatus(message, isError = false) {
    const status = document.getElementById('noteStatus');
    status.textContent = message;
    status.classList.toggle('error-text', isError);
}

function preparePersonalNoteLinks(container) {
    container.querySelectorAll('a[href]').forEach(link => {
        let target;
        try {
            target = new URL(link.getAttribute('href'), window.location.href);
        } catch (_error) {
            link.removeAttribute('href');
            return;
        }
        if (target.protocol === 'http:' || target.protocol === 'https:') {
            if (target.origin !== window.location.origin) {
                link.target = '_blank';
                link.rel = 'noopener noreferrer';
            }
        } else if (target.protocol !== 'mailto:') {
            link.removeAttribute('href');
        }
    });
}

function renderPersonalNote() {
    const rendered = document.getElementById('noteRendered');
    const empty = document.getElementById('noteEmptyState');
    const hasNote = Boolean(window.currentPersonalNote.trim());
    rendered.innerHTML = window.currentPersonalNoteHtml;
    preparePersonalNoteLinks(rendered);
    rendered.hidden = !hasNote;
    empty.hidden = hasNote;
}

async function loadPersonalNote() {
    const resultId = document.getElementById('resultId').value;
    setNoteStatus('Loading note...');
    try {
        const response = await fetch(`/api/result/${resultId}/note`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Failed to load note');
        window.currentPersonalNote = data.note || '';
        window.currentPersonalNoteHtml = data.rendered_html || '';
        window.personalNoteLoaded = true;
        renderPersonalNote();
        document.getElementById('editNoteButton').disabled = false;
        setNoteStatus(window.currentPersonalNote ? 'Note loaded.' : 'No note saved yet.');
    } catch (error) {
        setNoteStatus(error.message, true);
    }
}

function resizeNoteEditor() {
    const editor = document.getElementById('noteEditor');
    const scrollX = window.scrollX;
    const scrollY = window.scrollY;
    const documentHeight = document.documentElement.scrollHeight;
    const distanceFromBottom = documentHeight - (scrollY + window.innerHeight);
    editor.style.height = 'auto';
    editor.style.height = `${Math.max(180, editor.scrollHeight)}px`;
    const resizedDocumentHeight = document.documentElement.scrollHeight;
    const targetY = distanceFromBottom <= 2
        ? resizedDocumentHeight - window.innerHeight - distanceFromBottom
        : scrollY;
    window.scrollTo(scrollX, Math.max(0, targetY));
}

function focusNoteEditor(editor) {
    const scrollX = window.scrollX;
    const scrollY = window.scrollY;
    editor.focus({ preventScroll: true });
    window.scrollTo(scrollX, scrollY);
}

function editPersonalNote() {
    const editor = document.getElementById('noteEditor');
    editor.value = window.currentPersonalNote;
    document.getElementById('noteReadMode').hidden = true;
    document.getElementById('noteEditMode').hidden = false;
    document.getElementById('editNoteButton').hidden = true;
    resizeNoteEditor();
    focusNoteEditor(editor);
    setNoteStatus('Editing Markdown. Save or cancel your changes.');
}

function cancelPersonalNoteEdit() {
    document.getElementById('noteEditMode').hidden = true;
    document.getElementById('noteReadMode').hidden = false;
    document.getElementById('editNoteButton').hidden = false;
    setNoteStatus(window.currentPersonalNote ? 'Note loaded.' : 'No note saved yet.');
}

async function savePersonalNote() {
    const resultId = document.getElementById('resultId').value;
    const editor = document.getElementById('noteEditor');
    const saveButton = document.getElementById('saveNoteButton');
    saveButton.disabled = true;
    setNoteStatus('Saving note...');
    try {
        const response = await fetch(`/api/result/${resultId}/note`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ note: editor.value })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Failed to save note');
        window.currentPersonalNote = data.note;
        window.currentPersonalNoteHtml = data.rendered_html || '';
        renderPersonalNote();
        cancelPersonalNoteEdit();
        setNoteStatus('Note saved.');
    } catch (error) {
        setNoteStatus(error.message, true);
    } finally {
        saveButton.disabled = false;
    }
}

function replaceNoteSelection(prefix, suffix = prefix, placeholder = '') {
    const editor = document.getElementById('noteEditor');
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    const selected = editor.value.slice(start, end) || placeholder;
    editor.setRangeText(`${prefix}${selected}${suffix}`, start, end, 'select');
    editor.selectionStart = start + prefix.length;
    editor.selectionEnd = start + prefix.length + selected.length;
    focusNoteEditor(editor);
    resizeNoteEditor();
}

function insertNoteBlock(block) {
    const editor = document.getElementById('noteEditor');
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    const before = editor.value.slice(0, start);
    const after = editor.value.slice(end);
    const leading = before && !before.endsWith('\n\n') ? (before.endsWith('\n') ? '\n' : '\n\n') : '';
    const trailing = after && !after.startsWith('\n\n') ? (after.startsWith('\n') ? '\n' : '\n\n') : '';
    const insertion = `${leading}${block}${trailing}`;
    editor.setRangeText(insertion, start, end, 'end');
    focusNoteEditor(editor);
    resizeNoteEditor();
}

function wrapNoteCodeBlock() {
    const editor = document.getElementById('noteEditor');
    const selected = editor.value.slice(editor.selectionStart, editor.selectionEnd) || 'code';
    insertNoteBlock(`\`\`\`\n${selected}\n\`\`\``);
}

function prefixNoteLines(prefix) {
    const editor = document.getElementById('noteEditor');
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    const lineStart = editor.value.lastIndexOf('\n', start - 1) + 1;
    const nextBreak = editor.value.indexOf('\n', end);
    const lineEnd = nextBreak === -1 ? editor.value.length : nextBreak;
    const selectedLines = editor.value.slice(lineStart, lineEnd) || '';
    const replacement = selectedLines.split('\n').map(line => `${prefix}${line}`).join('\n');
    const mapOffset = absoluteOffset => {
        const relativeOffset = absoluteOffset - lineStart;
        const lineIndex = selectedLines.slice(0, relativeOffset).split('\n').length - 1;
        return absoluteOffset + (prefix.length * (lineIndex + 1));
    };
    const newStart = mapOffset(start);
    const newEnd = mapOffset(end);
    editor.setRangeText(replacement, lineStart, lineEnd, 'select');
    editor.selectionStart = newStart;
    editor.selectionEnd = newEnd;
    focusNoteEditor(editor);
    resizeNoteEditor();
}

function formatNoteSelection(format) {
    const linePrefixes = {
        h1: '# ', h2: '## ', h3: '### ', bullet: '- ', numbered: '1. ',
        task: '- [ ] ', quote: '> '
    };
    if (linePrefixes[format]) {
        prefixNoteLines(linePrefixes[format]);
        return;
    }
    const wrappers = {
        bold: ['**', '**', 'bold text'],
        italic: ['*', '*', 'italic text'],
        strike: ['~~', '~~', 'struck text'],
        code: ['`', '`', 'code'],
        link: ['[', '](https://example.com)', 'link text'],
        image: ['![', '](https://example.com/image.png)', 'alt text']
    };
    const wrapper = wrappers[format];
    if (wrapper) {
        replaceNoteSelection(...wrapper);
        return;
    }
    if (format === 'codeblock') wrapNoteCodeBlock();
    if (format === 'hr') insertNoteBlock('---');
    if (format === 'table') {
        insertNoteBlock('| Column 1 | Column 2 |\n| --- | --- |\n| Value 1 | Value 2 |');
    }
    if (format === 'footnote') {
        insertNoteBlock('Reference[^1]\n\n[^1]: Footnote text');
    }
}

function noteCursorIsInsideFence(editor) {
    const linesBeforeCursor = editor.value.slice(0, editor.selectionStart).split('\n');
    let openFenceCharacter = null;
    linesBeforeCursor.forEach(line => {
        const match = line.match(/^\s*(`{3,}|~{3,})/);
        if (!match) return;
        const fenceCharacter = match[1][0];
        if (openFenceCharacter === fenceCharacter) {
            openFenceCharacter = null;
        } else if (!openFenceCharacter) {
            openFenceCharacter = fenceCharacter;
        }
    });
    return openFenceCharacter !== null;
}

function continueNoteMarkdownBlock(event, editor) {
    if (event.key !== 'Enter' || event.shiftKey || event.altKey ||
            event.ctrlKey || event.metaKey || editor.selectionStart !== editor.selectionEnd ||
            noteCursorIsInsideFence(editor)) {
        return false;
    }

    const cursor = editor.selectionStart;
    const lineStart = editor.value.lastIndexOf('\n', cursor - 1) + 1;
    const nextBreak = editor.value.indexOf('\n', cursor);
    const lineEnd = nextBreak === -1 ? editor.value.length : nextBreak;
    const line = editor.value.slice(lineStart, lineEnd);
    const patterns = [
        {
            expression: /^(\s*)([-+*])\s+\[([ xX])\]\s?(.*)$/,
            prefix: match => `${match[1]}${match[2]} [ ] `,
            content: match => match[4]
        },
        {
            expression: /^(\s*)([-+*])\s+(.*)$/,
            prefix: match => `${match[1]}${match[2]} `,
            content: match => match[3]
        },
        {
            expression: /^(\s*)(\d+)([.)])\s+(.*)$/,
            prefix: match => `${match[1]}${Number(match[2]) + 1}${match[3]} `,
            content: match => match[4]
        },
        {
            expression: /^(\s*(?:>\s*)+)(.*)$/,
            prefix: match => match[1],
            content: match => match[2]
        }
    ];
    const pattern = patterns.find(candidate => candidate.expression.test(line));
    if (!pattern) return false;

    const match = line.match(pattern.expression);
    event.preventDefault();
    if (!pattern.content(match).trim()) {
        editor.setRangeText('', lineStart, lineEnd, 'end');
    } else {
        editor.setRangeText(`\n${pattern.prefix(match)}`, cursor, cursor, 'end');
    }
    resizeNoteEditor();
    return true;
}

function indentNoteMarkdownBlock(event, editor) {
    if (event.key !== 'Tab' || event.ctrlKey || event.metaKey || event.altKey) return false;

    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    const lineStart = editor.value.lastIndexOf('\n', start - 1) + 1;
    const nextBreak = editor.value.indexOf('\n', end);
    const lineEnd = nextBreak === -1 ? editor.value.length : nextBreak;
    const selectedLines = editor.value.slice(lineStart, lineEnd);
    const markdownBlock = /^\s*(?:[-+*]\s+(?:\[[ xX]\]\s*)?|\d+[.)]\s+|>\s*)/;
    const lines = selectedLines.split('\n');
    if (!lines.some(line => markdownBlock.test(line))) return false;

    event.preventDefault();
    const changes = [];
    let originalLineOffset = 0;
    let replacement;
    if (event.shiftKey) {
        replacement = lines.map(line => {
            const indentation = line.match(/^(?: {1,2}|\t)/)?.[0] || '';
            changes.push({ position: originalLineOffset, removed: indentation.length, added: 0 });
            originalLineOffset += line.length + 1;
            return line.slice(indentation.length);
        }).join('\n');
    } else {
        replacement = lines.map(line => {
            changes.push({ position: originalLineOffset, removed: 0, added: 2 });
            originalLineOffset += line.length + 1;
            return `  ${line}`;
        }).join('\n');
    }
    const mapOffset = absoluteOffset => {
        const relativeOffset = absoluteOffset - lineStart;
        let adjustment = 0;
        for (const change of changes) {
            if (relativeOffset < change.position) break;
            if (change.removed && relativeOffset < change.position + change.removed) {
                return lineStart + change.position + adjustment;
            }
            adjustment += change.added - change.removed;
        }
        return absoluteOffset + adjustment;
    };
    const newStart = mapOffset(start);
    const newEnd = mapOffset(end);
    editor.setRangeText(replacement, lineStart, lineEnd, 'select');
    editor.selectionStart = newStart;
    editor.selectionEnd = newEnd;
    resizeNoteEditor();
    return true;
}

function handleNoteEditorKeydown(event) {
    const editor = event.currentTarget;
    if (continueNoteMarkdownBlock(event, editor) || indentNoteMarkdownBlock(event, editor)) return;

    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    const shortcuts = {
        b: 'bold',
        i: 'italic',
        k: 'link'
    };
    if (event.shiftKey && key === 'x') shortcuts.x = 'strike';
    if (event.shiftKey && key === '7') shortcuts['7'] = 'numbered';
    if (event.shiftKey && key === '8') shortcuts['8'] = 'bullet';
    if (event.shiftKey && key === '9') shortcuts['9'] = 'task';
    if (shortcuts[key]) {
        event.preventDefault();
        formatNoteSelection(shortcuts[key]);
    } else if (key === 'enter') {
        event.preventDefault();
        savePersonalNote();
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const editor = document.getElementById('noteEditor');
    if (editor) {
        editor.addEventListener('input', resizeNoteEditor);
        editor.addEventListener('keydown', handleNoteEditorKeydown);
        document.querySelectorAll('.notes-toolbar button').forEach(button => {
            button.addEventListener('mousedown', event => event.preventDefault());
        });
    }
});

// ===== Blog Post Generation =====

function generateBlogPost(strategyData, comparisonData, validationData) {
    const m = { ...strategyData };
    for (const key of Object.keys(window.currentRatioNotes || {})) delete m[key];
    const strategyName = document.getElementById('strategyName')?.textContent || 'Strategy';
    const timeframe = document.getElementById('timeframe')?.textContent || 'Unknown';

    const totalReturn = (m.profit_total || 0) * 100;
    const sharpe = m.sharpe || 0;
    const maxDD = (m.max_drawdown_account || 0) * 100;
    const winRate = (m.winrate || 0) * 100;
    const profitFactor = m.profit_factor || 0;
    const totalTrades = m.total_trades || 0;
    const tradesPerDay = m.trades_per_day || 0;
    const avgTrade = (m.profit_mean || 0) * 100;
    const sortino = m.sortino || 0;
    const calmar = m.calmar || 0;
    const maxWins = m.max_consecutive_wins || 0;
    const maxLosses = m.max_consecutive_losses || 0;
    const avgDuration = m.holding_avg || 'N/A';

    // Determine sentiments
    const sentiment = totalReturn > 50 ? 'impressive' : totalReturn > 20 ? 'solid' : totalReturn > 0 ? 'modest' : 'challenging';
    const sharpeAssessment = sharpe > 2 ? 'excellent' : sharpe > 1.5 ? 'strong' : sharpe > 1 ? 'acceptable' : 'below expectations';
    const ddAssessment = Math.abs(maxDD) < 20 ? 'well-managed' : Math.abs(maxDD) < 35 ? 'moderate' : 'significant';
    const winAssessment = winRate > 65 ? 'exceptional' : winRate > 55 ? 'strong' : winRate > 45 ? 'balanced' : 'conservative';
    const pfAssessment = profitFactor > 2 ? 'excellent' : profitFactor > 1.5 ? 'solid' : profitFactor > 1.25 ? 'acceptable' : 'marginal';
    const frequencyNote = tradesPerDay > 5 ? 'highly active trading approach' : tradesPerDay > 1 ? 'moderate trading frequency' : 'selective, low-frequency approach';

    let overall;
    if (totalReturn > 30 && sharpe > 1.5 && Math.abs(maxDD) < 25) {
        overall = 'strong performer with compelling risk-adjusted returns';
    } else if (totalReturn > 15 && sharpe > 1 && Math.abs(maxDD) < 35) {
        overall = 'solid performer that merits further consideration';
    } else if (totalReturn > 0 && sharpe > 0.5) {
        overall = 'modest performer that may benefit from optimization';
    } else {
        overall = 'strategy that requires significant refinement before live trading';
    }

    // Get best/worst trades
    const trades = m.trades || [];
    let bestTrade = 0, worstTrade = 0;
    if (trades.length > 0) {
        bestTrade = Math.max(...trades.map(t => (t.profit_ratio || 0) * 100));
        worstTrade = Math.min(...trades.map(t => (t.profit_ratio || 0) * 100));
    }

    // Build blog post HTML
    let html = `
        <div class="blog-post-text">
            <h4>Introduction</h4>
            <p>In this comprehensive backtest analysis, we're examining the <strong>${strategyName}</strong> trading strategy running on the ${timeframe} timeframe. This strategy was backtested over the period from ${m.backtest_start || 'N/A'} to ${m.backtest_end || 'N/A'}, generating a total of ${totalTrades} trades. Let's dive into the performance metrics and see how this strategy performed.</p>

            <h4>The Big Picture: Overall Performance</h4>
            <p>The strategy delivered a <strong>${sentiment}</strong> total return of ${totalReturn.toFixed(2)}% over the backtest period.`;

    if (sharpe) {
        html += ` From a risk-adjusted perspective, the Sharpe ratio of ${sharpe.toFixed(2)} is ${sharpeAssessment}, indicating ${sharpe > 1.5 ? 'strong' : sharpe > 1 ? 'moderate' : 'weak'} risk-adjusted returns.`;
    }

    html += ` However, it's crucial to note that the strategy experienced a maximum drawdown of ${maxDD.toFixed(2)}%, which is ${ddAssessment} and something to carefully consider for position sizing.</p>

            <h4>Trade Quality and Consistency</h4>
            <p>Looking at trade-level statistics, the strategy achieved a win rate of ${winRate.toFixed(2)}%. This ${winAssessment} win rate`;

    if (profitFactor) {
        html += ` is complemented by a profit factor of ${profitFactor.toFixed(2)}, which is ${pfAssessment}. This means that for every dollar lost, the strategy made $${profitFactor.toFixed(2)}.`;
    }

    html += ` On average, each trade generated ${avgTrade.toFixed(2)}% profit.</p>

            <h4>Risk Management Analysis</h4>
            <p>When it comes to risk management, several key metrics stand out.`;

    if (sortino) {
        const sortinoNote = sortino > 2 ? 'shows excellent downside risk management' : sortino > 1.5 ? 'indicates solid downside protection' : 'suggests moderate downside management';
        html += ` The Sortino ratio of ${sortino.toFixed(2)} ${sortinoNote}.`;
    }

    if (calmar) {
        const calmarNote = calmar > 2 ? 'is outstanding' : calmar > 1 ? 'is respectable' : 'suggests room for improvement';
        html += ` The Calmar ratio of ${calmar.toFixed(2)}, which measures return relative to maximum drawdown, ${calmarNote}.`;
    }

    html += ` The strategy showed a maximum consecutive winning streak of ${maxWins} trades and a maximum losing streak of ${maxLosses} trades, which ${maxLosses < 5 ? 'suggests good consistency' : maxLosses < 8 ? 'indicates potential volatility concerns' : 'highlights significant drawdown risk'}.</p>

            <h4>Trading Activity and Frequency</h4>
            <p>Over the backtest period, the strategy executed ${totalTrades} trades, averaging ${tradesPerDay.toFixed(2)} trades per day. This represents a ${frequencyNote}.`;

    if (avgDuration !== 'N/A') {
        html += ` The average trade duration was ${avgDuration},`;
    }

    if (trades.length > 0) {
        html += ` with the best single trade achieving ${bestTrade.toFixed(2)}% and the worst trade resulting in ${worstTrade.toFixed(2)}%.`;
    }

    html += `</p>

            <h4>Final Thoughts and Recommendations</h4>
            <p>In conclusion, the ${strategyName} strategy on the ${timeframe} timeframe presents as a ${overall}. As with any trading strategy, past performance does not guarantee future results, and proper risk management is essential.`;

    // Robustness validation mention
    if (validationData && validationData.status === 'complete' &&
        typeof validationData.overall_pass === 'boolean') {
        const passed = validationData.overall_pass;
        html += ` Importantly, this strategy <strong>${passed ? 'passed' : 'failed'}</strong> robustness validation testing, which ${passed ? 'provides additional confidence in its stability across different market conditions' : 'suggests caution and further optimization before live deployment'}.`;
    }

    html += `</p>

            <p style="margin-top: 1rem; font-style: italic;">For more detailed analysis including comprehensive charts, entry/exit signal breakdowns, and robustness validation results, please refer to the complete sections below. If you found this analysis helpful, don't forget to like, subscribe, and hit the notification bell for more algorithmic trading strategy reviews!</p>
        </div>
    `;

    return html;
}

function renderBlogPost(strategyData, comparisonData, validationData) {
    const section = document.getElementById('blogPostSection');
    const content = document.getElementById('blogPostContent');

    if (!section || !content) return;

    try {
        const blogHTML = generateBlogPost(strategyData, comparisonData, validationData);
        // Legacy generator is retained for compatibility only; never interpret its output as HTML.
        content.textContent = blogHTML;
        section.style.display = 'block';
    } catch (error) {
        console.error('Error generating blog post:', error);
        section.style.display = 'none';
    }
}

async function copyBlogPost(triggerEvent) {
    const content = document.getElementById('blogPostContent');
    if (!content) return;

    const sections = Array.from(content.querySelectorAll('h4, p'))
        .map(element => element.textContent.trim()).filter(Boolean);
    const text = (sections.length ? sections.join('\n\n') : content.textContent).trim();
    const btn = triggerEvent?.currentTarget || triggerEvent?.target;
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
        } else {
            const textarea = document.createElement('textarea');
            textarea.value = text;
            textarea.setAttribute('readonly', '');
            textarea.style.position = 'fixed';
            textarea.style.opacity = '0';
            document.body.appendChild(textarea);
            textarea.select();
            const copied = document.execCommand('copy');
            textarea.remove();
            if (!copied) throw new Error('Browser rejected the clipboard operation');
        }
        if (!btn) return;
        const originalText = btn.textContent;
        btn.textContent = '✅ Copied!';
        btn.style.background = 'var(--success-color)';

        setTimeout(() => {
            btn.textContent = originalText;
            btn.style.background = '';
        }, 2000);
    } catch (error) {
        console.error('Failed to copy:', error);
        alert('Failed to copy to clipboard');
    }
}

function toggleBlogPost(triggerEvent) {
    const content = document.querySelector('.blog-content');
    const btn = triggerEvent?.currentTarget || triggerEvent?.target;

    if (!content || !btn) return;

    if (content.style.display === 'none') {
        content.style.display = 'block';
        btn.textContent = '🔽 Collapse';
    } else {
        content.style.display = 'none';
        btn.textContent = '🔼 Expand';
    }
}

// Allow Enter key to send chat message
document.addEventListener('DOMContentLoaded', () => {
    const chatInput = document.getElementById('chatInput');
    if (chatInput) {
        chatInput.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') {
                sendChatMessage();
            }
        });
    }
});
