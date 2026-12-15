(function () {
    'use strict';
    let data;
    let renderedData;
    let loading = false;
    let requestId = 0;
    const exportLink = document.getElementById('periodMarkdown');
    const element = id => document.getElementById(id);
    const periodCharts = new Map();
    const resize = typeof ResizeObserver !== 'undefined'
        ? new ResizeObserver(entries => entries.forEach(({target}) => periodCharts.get(target)?.resize()))
        : null;
    if (!resize) window.addEventListener('resize', () => periodCharts.forEach(chart => chart.resize()));

    function packPairs() {
        const selected = Array.from(element('periodPairs').querySelectorAll('input:checked'), item => item.value);
        const params = new URLSearchParams();
        (selected.length ? selected : ['']).forEach(pair => params.append('pair', pair));
        return params;
    }

    function renderPairs() {
        exportLink.search = exportQuery();
        element('periodPairPicker').hidden = !data.available_pairs.length;
        const pairs = element('periodPairs');
        pairs.replaceChildren();
        for (const pair of data.available_pairs) {
            const label = document.createElement('label');
            label.className = 'checkbox-label';
            const check = document.createElement('input');
            check.type = 'checkbox';
            check.value = pair;
            check.checked = data.selected_pairs.includes(pair);
            label.append(check, document.createTextNode(pair));
            pairs.appendChild(label);
        }
    }

    function range(start, end) {
        return start && end ? `${start} – ${end}` : '—';
    }

    function renderTable(section, periods, names) {
        const head = section.querySelector('thead');
        head.replaceChildren();
        const header = head.insertRow();
        for (const label of ['Period', 'Requested UTC dates', 'Measured UTC dates', 'Coverage', ...names]) {
            const cell = document.createElement('th');
            cell.textContent = label;
            cell.scope = 'col';
            header.appendChild(cell);
        }
        const body = section.querySelector('tbody');
        body.replaceChildren();
        for (const period of periods) {
            const row = body.insertRow();
            const notes = [period.coverage];
            if (period.base_date) notes.push(`base ${period.base_date}`);
            if (period.provisional) notes.push('ongoing');
            if (period.bounds_partial) notes.push('incomplete BTC history');
            if (period.observations) notes.push(`${period.observations} daily closes`);
            for (const value of [
                period.label, range(period.start, period.end), range(period.measured_start, period.measured_end),
                notes.join(' · '), ...names.map(name => period.series[name]
                    && Number.isFinite(period.series[name].return_pct) ? `${period.series[name].return_pct.toFixed(2)}%` : '—')
            ]) StratScorerDOM.cell(row, value);
        }
    }

    function matchesBTC(points, btc) {
        return btc && btc.length === points.length && points.every((point, index) =>
            point[0] === btc[index][0] && point[2] === btc[index][2]
        );
    }

    function buildSeries(period, names, coincidentPairs) {
        return names.flatMap((name, benchmark) => {
            const item = period.chart_series[name];
            if (!item) return [];
            if (benchmark > 1 && matchesBTC(item.points, period.chart_series.BTC?.points)) {
                coincidentPairs.add(name);
                return [];
            }
            const color = benchmark === 0 ? '#2563eb' : benchmark === 1 ? '#bb5514' : '#748399';
            return [{
                name, type: 'line', showSymbol: false,
                itemStyle: {color}, z: benchmark === 1 ? 4 : 3,
                lineStyle: {
                    color, width: benchmark === 1 ? 3 : 2,
                    type: benchmark === 0 ? 'solid' : benchmark === 1 ? 'dashed' : 'dotted'
                },
                data: item.points.map(([date, , value]) => [date, value])
            }];
        });
    }

    function renderPeriod(grid, period, names, theme) {
        const coincidentPairs = new Set();
        const series = buildSeries(period, names, coincidentPairs);
        const card = StratScorerDOM.element('article', {className: 'period-chart-card'});
        grid.appendChild(card);
        card.appendChild(StratScorerDOM.element('h5', {
            text: period.label + (period.provisional ? ' · ongoing' : '')
        }));
        card.appendChild(StratScorerDOM.element('p', {
            className: 'text-muted',
            text: `Period: ${range(period.start, period.end)}`
        }));
        if (!series.length) {
            card.appendChild(StratScorerDOM.element('p', {
                className: 'text-muted',
                text: period.start ? 'No overlapping backtest data.' : 'BTC history does not define this window.'
            }));
            return;
        }

        card.appendChild(StratScorerDOM.element('p', {
            className: 'text-muted',
            text: `Measured: ${range(period.measured_start, period.measured_end)} UTC` +
                (period.coverage === 'partial' ? ' · partial coverage' : '')
        }));
        const chart = StratScorerDOM.element('div', {className: 'period-chart'});
        chart.setAttribute('role', 'img');
        chart.setAttribute('aria-label', `${period.label} strategy and BTC returns`);
        card.appendChild(chart);
        if (!series.some(item => item.name === 'BTC') || coincidentPairs.size) {
            card.appendChild(StratScorerDOM.element('p', {
                className: 'text-muted',
                text: coincidentPairs.size
                    ? `BTC also represents matching returns for ${[...coincidentPairs].join(', ')}.`
                    : 'BTC has no overlapping data in this period.'
            }));
        }
        const instance = echarts.init(chart);
        instance.setOption({
            useUTC: true, animation: false,
            legend: {type: 'scroll', textStyle: theme.legendTextStyle},
            grid: {left: 52, right: 16, top: 38, bottom: 34},
            tooltip: {
                trigger: 'axis', renderMode: 'richText', confine: true,
                axisPointer: {snap: false},
                formatter: items => [
                    ...items.map(item => `${item.value[0]} · ${item.seriesName}: ${item.value[1].toFixed(2)}%`)
                ].join('\n')
            },
            xAxis: {
                type: 'time', min: period.chart_start, max: period.chart_end,
                axisLabel: {hideOverlap: true, color: theme.textColor}
            },
            yAxis: {type: 'value', axisLabel: {formatter: '{value}%', color: theme.textColor}},
            series
        });
        periodCharts.set(chart, instance);
        resize?.observe(chart);
    }

    function renderGroup(section, names) {
        const periods = data.periods[section.dataset.periodGroup];
        const grid = section.querySelector('.period-chart-grid');
        grid.replaceChildren();
        const theme = getChartTheme();
        for (const period of periods) renderPeriod(grid, period, names, theme);
        if (!periods.length) grid.appendChild(StratScorerDOM.element('p', {
            text: data.backtest_coverage ? 'No periods overlap the saved backtest dates.' : 'No realized backtest date range is available.',
            className: 'text-muted'
        }));
        renderTable(section, periods, names);
    }

    function render() {
        if (!data || renderedData === data) return;
        renderedData = data;
        for (const [chart, instance] of periodCharts) {
            resize?.unobserve(chart);
            instance.dispose();
        }
        periodCharts.clear();
        const names = ['Strategy', 'BTC', ...data.selected_pairs];
        document.querySelectorAll('[data-period-group]').forEach(section => renderGroup(section, names));
        const coverage = data.backtest_coverage;
        element('periodStatus').textContent = [
            ...(coverage ? [`Backtest coverage: ${range(coverage.start, coverage.end)} UTC.`] : []),
            ...data.warnings
        ].join(' ');
        element('periodMethod').textContent = `${data.methodology} BTC source: ${data.sources.btc}, shared with BTC Comparison. Halving windows include all market conditions.`;
    }

    async function load(params) {
        const id = ++requestId;
        loading = true;
        element('periodStatus').textContent = 'Loading period performance…';
        try {
            const response = await fetch(`/api/result/${element('resultId').value}/period-performance${params ? '?' + params : ''}`);
            const payload = await response.json();
            if (id !== requestId) return;
            if (!response.ok) throw new Error(payload.error || 'Unable to load period performance.');
            data = payload;
            renderPairs();
            if (element('regimeStressTab').classList.contains('active')) render();
        } catch (error) {
            if (id === requestId) element('periodStatus').textContent = error.message;
        } finally {
            if (id === requestId) loading = false;
        }
    }

    element('applyPeriodPairs').addEventListener('click', () => load(packPairs()));
    function exportQuery() {
        return data ? new URLSearchParams(data.selected_pairs.length
            ? data.selected_pairs.map(pair => ['pair', pair]) : [['pair', '']]).toString() : '';
    }

    window.StratScorerPeriods = {
        open() {
            if (data) render();
            else if (!loading) load();
        },
        exportQuery
    };
}());
