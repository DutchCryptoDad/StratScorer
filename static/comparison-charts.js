(function () {
    'use strict';

    const payload = JSON.parse(document.getElementById('comparisonChartData').textContent);
    const root = document.documentElement;
    const runColors = ['#2563eb', '#9c3ccc', '#168674', '#bc5c14'];
    const outcomeColors = ['#229351', '#8896ac', '#d84b58'];
    const css = name => getComputedStyle(root).getPropertyValue(name).trim();

    function sharedScale(field, baseline) {
        let low = baseline;
        let high = baseline;
        for (const run of payload.runs) {
            for (const value of run[field] || []) {
                low = Math.min(low, value);
                high = Math.max(high, value);
            }
        }
        if (low === high) {
            low -= 1;
            if (field !== 'drawdown') high += 1;
        }
        const targetStep = (high - low) / 4;
        const magnitude = 10 ** Math.floor(Math.log10(targetStep));
        const interval = Math.ceil(targetStep / magnitude) * magnitude;
        return {
            min: Math.floor(low / interval) * interval,
            max: Math.ceil(high / interval) * interval,
            interval
        };
    }

    const scales = {
        equity: sharedScale('equity', 100),
        drawdown: sharedScale('drawdown', 0),
        monthly: sharedScale('monthly', 0)
    };

    function baseOption(options = {}) {
        return {
            useUTC: true,
            animation: false,
            textStyle: {color: css('--text-primary')},
            grid: {left: 52, right: 12, top: 12, bottom: 28},
            tooltip: {
                trigger: 'axis', renderMode: 'richText', confine: true,
                backgroundColor: css('--card-bg'), borderColor: css('--border-color'),
                textStyle: {color: css('--text-primary')}
            },
            ...options
        };
    }

    function valueAxis(unit) {
        return {
            type: 'value',
            axisLabel: {formatter: `{value}${unit}`, color: css('--text-secondary')},
            splitLine: {lineStyle: {color: css('--border-color')}}
        };
    }

    function formatValue(value, unit) {
        const numeric = Array.isArray(value) ? value.at(-1) : value;
        return typeof numeric === 'number' ? `${numeric.toFixed(2)}${unit}` : '—';
    }

    function timelineOption(run, field, color) {
        const monthly = field === 'monthly';
        const unit = field === 'equity' ? '' : '%';
        const xAxis = monthly
            ? {type: 'category', data: payload.months}
            : {type: 'time', min: payload.dates[0], max: payload.dates.at(-1)};
        const series = monthly
            ? {type: 'bar', data: run.monthly}
            : {
                type: 'line', showSymbol: false, step: 'end', lineStyle: {width: 2},
                data: payload.dates.map((day, index) => [day, run[field][index]])
            };
        const option = baseOption({
            xAxis: {...xAxis, axisLabel: {hideOverlap: true, color: css('--text-secondary')}},
            yAxis: {...valueAxis(unit), ...scales[field]},
            series: [{...series, itemStyle: {color}}]
        });
        option.tooltip.valueFormatter = value => formatValue(value, unit);
        if (monthly && payload.months.length > 18) {
            option.grid.bottom = 51;
            option.dataZoom = [{type: 'slider', bottom: 4, height: 14}];
        }
        return option;
    }

    function outcomesOption(run) {
        const total = run.outcomes.reduce((sum, value) => sum + value, 0);
        const option = baseOption({
            grid: {left: 16, right: 42, top: 12, bottom: 28},
            xAxis: {...valueAxis('%'), min: 0, max: 100, interval: 25},
            yAxis: {type: 'category', data: ['Outcomes'], show: false},
            series: ['Wins', 'Draws', 'Losses'].map((name, index) => ({
                name, type: 'bar', stack: 'outcomes', barMaxWidth: 32, itemStyle: {color: outcomeColors[index]},
                data: [100 * run.outcomes[index] / total]
            }))
        });
        option.tooltip.formatter = items => items.map(item =>
            `${item.seriesName}: ${run.outcomes[item.seriesIndex]} (${formatValue(item.value, '%')})`
        ).join('\n');
        return option;
    }

    const charts = [];
    const monthlyCharts = [];
    for (const element of document.querySelectorAll('[data-comparison-plot]')) {
        const {comparisonPlot: field, runIndex} = element.dataset;
        const run = payload.runs[Number(runIndex)];
        if (!window.echarts) {
            element.textContent = 'Chart unavailable.';
            continue;
        }
        const options = field === 'outcomes'
            ? () => outcomesOption(run)
            : () => timelineOption(run, field, runColors[runIndex]);
        const chart = window.echarts.init(element);
        chart.setOption(options());
        charts.push({chart, options});
        if (field === 'monthly') monthlyCharts.push(chart);
    }
    if (monthlyCharts.length > 1 && payload.months.length > 18) window.echarts.connect(monthlyCharts);

    window.addEventListener('resize', () => charts.forEach(({chart}) => chart.resize()));
    const theme = new MutationObserver(() => {
        charts.forEach(({chart, options}) => chart.setOption(options()));
    });
    theme.observe(root, {attributes: true, attributeFilter: ['data-theme']});
}());
