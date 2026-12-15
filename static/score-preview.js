window.ScorePreview = (() => {
    'use strict';
    const names = {performance: 'Performance', robustness: 'Robustness', risk: 'Risk', confidence: 'Evidence Confidence', overall: 'Overall'};
    const tabs = {performance: 'performanceScore', robustness: 'validation', risk: 'risk', confidence: 'confidence'};
    const notes = {
        performance: 'Return and reward per unit of risk. Engine ratios use Freqtrade definitions.',
        robustness: 'Stability and sensitivity. Legacy pass/fail diagnostics remain below for comparison.',
        risk: 'Only maximum drawdown (30 points) uses the larger of sampled wallet and realized daily declines. The other 70 points use realized daily balances. Losses between samples may be missed.',
        confidence: 'Sample coverage only. A high score cannot establish independence or exclude overfitting.'
    };
    const number = (v, digits = 2) => Number.isFinite(v) ? v.toFixed(digits) : 'N/A';
    const color = v => !Number.isFinite(v) ? 'missing' : v >= 70 ? 'high' : v >= 50 ? 'mid' : 'low';
    function add(parent, tag, text, cls = '') {
        const node = document.createElement(tag);
        node.className = cls;
        node.textContent = text;
        parent.appendChild(node);
        return node;
    }
    function bar(parent, value) {
        const line = add(parent, 'span', '', 'preview-track');
        add(line, 'span', '', 'preview-fill').style.width = value + '%';
    }
    async function read(id, suffix = '') {
        const response = await fetch('/api/result/' + id + '/score-preview' + suffix);
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Score unavailable');
        return result;
    }
    function createOverallCell(row, result) {
        const cell = row.insertCell();
        cell.dataset.metric = 'overall';
        const value = result.overall_score;
        const link = add(cell, 'a', number(value), 'preview-link ' + color(value));
        link.href = '/report/' + result.id + '#score-overall';
        link.title = 'Overall · ' + (result.overall_status || 'No saved Overall for this run');
    }
    function createCells(row, id) {
        row.dataset.run = id;
        for (const key of Object.keys(names)) {
            const cell = row.insertCell();
            cell.dataset.metric = key;
            const link = add(cell, 'a', '…', 'preview-link');
            link.href = '/report/' + id + '#score-' + key;
            link.title = names[key];
        }
    }
    async function loadRows(body) {
        const queue = Array.from(body.rows);
        const headers = body.closest('table').querySelectorAll('th');
        for (let i = 5; i <= 9; i++) headers[i].style.pointerEvents = 'none';
        async function worker() {
            while (queue.length) {
                const row = queue.shift();
                let result;
                try { result = await read(row.dataset.run, '?view=summary'); }
                catch (error) { result = {reason: error.message}; }
                for (const cell of row.querySelectorAll('[data-metric]')) {
                    const key = cell.dataset.metric;
                    const v = key === 'overall' ? result.overall : result.sections?.[key]?.score;
                    const link = cell.firstChild;
                    link.textContent = number(v);
                    link.title = names[key] + ' · ' + (result.reason || result.status);
                    link.classList.add(color(v));
                    if (result.warnings?.length) link.title += ' · ' + result.warnings.join(' ');
                    if (key === 'performance' && result.no_losing_trades)
                        add(link, 'small', 'No losing trades observed', 'preview-limited');
                    if (key === 'risk' && result.risk_basis === 'daily_only')
                        add(link, 'small', 'Realized only', 'preview-limited');
                    if (key === 'overall' && result.status === 'Limited evidence')
                        add(link, 'small', result.sample_gaps?.[0] || 'Limited evidence', 'preview-limited');
                    if (key === 'overall' && row.dataset.fallback)
                        add(link, 'small', 'Stored fallback', 'preview-limited');
                    if (key === 'overall' && result.status === 'No trades')
                        add(link, 'small', 'No trades', 'preview-limited');
                    if (result.indicative) {
                        link.title += ' · ' + sampleWarning(result);
                        if (key === 'overall') add(link, 'small', 'Indicative', 'preview-limited');
                    }
                    if (Number.isFinite(v)) cell.dataset.value = v;
                }
            }
        }
        await Promise.all([worker(), worker()]);
        for (let i = 5; i <= 9; i++) headers[i].style.pointerEvents = '';
    }
    function sampleWarning(result) {
        return 'Indicative · Limited evidence from ' + result.trades + ' trades across ' +
            result.active_days + ' close dates. Robustness uses at least ' + result.period_minimum +
            ' closes per period (' + result.eligible_half_years + ' half-years and ' +
            result.eligible_windows + ' overlapping windows). A few trades can dominate the result. ' +
            'Confidence and validation still require 10 closes per period.';
    }
    function panel(container, key, result) {
        container.replaceChildren();
        const section = result.sections[key];
        add(container, 'h3', names[key] + '  ·  ' + number(section?.score) + ' / 100');
        add(container, 'p', notes[key], 'preview-muted');
        if (result.indicative) add(container, 'p', sampleWarning(result), 'score-caution');
        if (!section) return;
        if (key === 'performance')
            add(container, 'p', 'Available indicator weight ' + result.performance_coverage_pct + '%. Missing weights are never redistributed.');
        if (key === 'performance' || key === 'risk')
            for (const warning of result.warnings || []) add(container, 'p', warning, 'score-caution');
        const head = add(container, 'div', '', 'preview-grid preview-head');
        for (const title of ['Indicator', 'Measured', 'Score', 'Weight', 'Points']) add(head, 'span', title);
        for (const row of section.rows) {
            const item = add(container, 'details', '');
            const summary = add(item, 'summary', '', 'preview-grid');
            add(summary, 'span', row.label);
            add(summary, 'span', row.value == null ? 'N/A' : number(row.value) + ' ' + row.unit);
            const score = add(summary, 'span', row.weight ? number(row.score) : 'Context', 'preview-value ' + color(row.score));
            if (row.score != null) bar(score, row.score);
            add(summary, 'span', row.weight ? row.weight + '%' : '—');
            add(summary, 'span', row.weight ? number(row.contribution) : '—');
            add(item, 'p', row.method);
            if (row.weight) {
                if (row.score != null) {
                    add(item, 'p', 'Score = 100 × clamp((' + row.value + ' − ' + row.low + ') / (' + row.high + ' − ' +
                        row.low + '), 0, 1) = ' + number(row.score, 4) + '.');
                }
                add(item, 'p', 'Linear scale from ' + row.low + ' ' + row.unit + ' (0 points) to ' +
                    row.high + ' ' + row.unit + ' (100 points), clipped to 0–100. ' +
                    (row.value == null ? 'Required input unavailable. This section cannot be scored.'
                        : 'Contribution = score × ' + row.weight + '%. ' +
                        (row.high > row.low ? 'Higher is better.' : 'Lower is better.')));
            } else add(item, 'p', 'Context only. Excluded from the weighted score.');
        }
    }
    function openTab() {
        const key = location.hash.slice(7);
        if (key === 'stored' && location.hash === '#score-stored') {
            window.switchReportTab('performance');
            document.getElementById('storedFormula').open = true;
            document.getElementById('scoreSummary').scrollIntoView();
            return;
        }
        if (!location.hash.startsWith('#score-') || !Object.hasOwn(names, key)) return;
        window.switchReportTab(tabs[key] || 'performance');
        if (key === 'overall') document.getElementById('previewFormula').open = true;
        document.getElementById('scoreSummary').scrollIntoView({block: 'start'});
    }
    function show(result) {
        const root = document.getElementById('scoreSummary');
        root.replaceChildren();
        const caption = add(root, 'div', '', 'preview-caption');
        add(caption, 'strong', 'Score breakdown');
        add(caption, 'span', result.status);
        if (result.days) add(caption, 'span', result.start + ' – ' + result.end + ' UTC  ·  ' + result.trades + ' trades');
        if (result.indicative) add(root, 'p', sampleWarning(result), 'score-caution');
        for (const warning of result.warnings || []) add(root, 'p', warning, 'score-caution');
        if (result.risk_basis === 'daily_and_wallet')
            add(root, 'p', 'Maximum drawdown uses the larger decline · realized daily ' + number(result.realized_daily_drawdown_pct) +
                '% · sampled wallet ' + number(result.wallet_drawdown_pct) + '%. Other risk measures use realized daily balances.', 'preview-muted');
        if (result.sample_gaps?.length && result.status === 'Limited evidence')
            add(root, 'p', 'Below standard minimums · ' + result.sample_gaps.join(' · '), 'score-caution');
        const cards = add(root, 'div', '', 'preview-cards');
        const original = add(cards, 'a', '', 'preview-card missing');
        original.href = '#score-stored';
        original.onclick = () => { if (location.hash === original.hash) openTab(); };
        add(original, 'span', 'Stored score');
        add(original, 'strong', number(result.stored));
        for (const [key, name] of Object.entries(names)) {
            const v = key === 'overall' ? result.overall : result.sections[key]?.score;
            const card = add(cards, 'a', '', 'preview-card ' + color(v));
            card.href = '#score-' + key;
            card.addEventListener('click', () => { if (location.hash === card.hash) openTab(); });
            add(card, 'span', name);
            add(card, 'strong', number(v));
            if (v != null) bar(card, v);
        }
        if (result.last_close) {
            add(root, 'p', 'Trade closes from ' + result.first_close + ' to ' + result.last_close +
                ' · ' + result.active_days + ' distinct days within ' + result.days + ' calendar days.', 'preview-muted');
        }
        if (result.reason) add(root, 'p', result.reason + ' Interpret available values with caution.', 'preview-warning');
        const stored = add(root, 'details', '');
        stored.id = 'storedFormula';
        add(stored, 'summary', 'Stored score details');
        stored.ontoggle = async () => {
            if (!stored.open || stored.children.length > 1) return;
            const text = add(stored, 'p', 'Loading…');
            try {
                const response = await fetch('/api/result/' + result.result_id + '/score-history');
                const match = (await response.json()).find(x => x.scoring_version === result.stored_version && x.total_score === result.stored);
                const components = Object.entries(match?.components || {}).filter(([, v]) => Number.isFinite(v));
                text.textContent = components.map(([k, v]) => k.replaceAll('_', ' ') + ' ' + number(v)).join(' · ') ||
                    'No stored breakdown for this score.';
                if (match?.score_presentation?.reason) add(stored, 'p', match.score_presentation.reason);
            } catch { text.textContent = 'Stored score history unavailable.'; }
        };
        const formula = add(root, 'details', '');
        formula.id = 'previewFormula';
        add(formula, 'summary', 'How Overall is calculated');
        add(formula, 'p', Object.entries(result.weights).map(([k, w]) => '(1 + ' + names[k] + ') ^ ' + w / 100).join(' × ') +
            ' − 1 = ' + number(result.overall) + '. Missing inputs earn no points. No trades earn zero. Invalid archives cannot establish Overall.');
        add(formula, 'p', result.version + ' · Experimental research weights. See Risk for wallet coverage. Confidence measures sample coverage. No independent validation of predictive power.');
        for (const node of document.querySelectorAll('[data-score]')) panel(node, node.dataset.score, result);
        window.addEventListener('hashchange', openTab);
        openTab();
    }
    document.addEventListener('DOMContentLoaded', async () => {
        const root = document.getElementById('scoreSummary');
        if (!root) return;
        root.textContent = 'Calculating experimental scores…';
        try { show(await read(document.getElementById('resultId').value)); }
        catch (error) {
            for (const node of [root, ...document.querySelectorAll('[data-score]')]) {
                node.textContent = 'Score preview unavailable. ' + error.message;
            }
        }
    });
    return {createCells, createOverallCell, loadRows};
})();
