(function () {
    'use strict';

    const common = window.StratScorerBacktests;
    let page = 1;
    let sort = 'name';
    let direction = 'asc';
    let coverageRequest = 0;

    function renderSummary(summary) {
        const container = document.getElementById('coverageSummary');
        StratScorerDOM.clear(container);
        const cards = [
            ['all', 'Available', summary.total_available, ''],
            ['succeeded', 'Succeeded', summary.tested, 'success'],
            ['in_progress', 'In progress', summary.in_progress, 'warning'],
            ['failed', 'Failed', summary.failed, 'danger'],
            ['not_tested', 'Not tested', summary.not_tested, 'muted'],
            ['missing', 'Missing', summary.missing, 'muted']
        ];
        cards.forEach(([status, label, count, className]) => {
            const card = common.button('', `coverage-card ${className}`, () => {
                document.getElementById('coverageStatus').value = status;
                loadCoverage(1);
            });
            card.dataset.filter = status;
            card.append(
                StratScorerDOM.element('span', { text: label, className: 'coverage-label' }),
                StratScorerDOM.element('span', { text: String(count || 0), className: 'coverage-value' })
            );
            container.appendChild(card);
        });
    }

    function renderRows(rows) {
        const body = document.getElementById('coverageBody');
        StratScorerDOM.clear(body);
        if (!rows.length) {
            StratScorerDOM.emptyTable(body, 'No strategies match these filters', 8, 'no-data');
            return;
        }
        rows.forEach(strategy => {
            const row = body.insertRow();
            StratScorerDOM.cell(row, strategy.name || '-');
            StratScorerDOM.cell(row, strategy.filename || 'Missing');
            const statusCell = StratScorerDOM.cell(row, '');
            statusCell.appendChild(common.badge(strategy.status));
            StratScorerDOM.cell(row, String(strategy.total_backtests || 0));
            StratScorerDOM.cell(row, String(strategy.failed_jobs || 0));
            StratScorerDOM.cell(row, String(strategy.pending_jobs || 0));
            StratScorerDOM.cell(row, common.formatDate(strategy.last_tested));
            const actions = StratScorerDOM.cell(row, '');
            if (strategy.file_exists) {
                const run = StratScorerDOM.element('a', { text: 'Run', className: 'btn-detail' });
                run.href = `/run?strategy=${encodeURIComponent(strategy.name)}`;
                actions.appendChild(run);
            }
            if (strategy.total_backtests || strategy.failed_jobs || strategy.pending_jobs) {
                const latest = common.button('Latest job', 'btn-detail', () => viewLatestJob(strategy.name));
                actions.appendChild(latest);
            }
        });
    }

    function updateSortIndicators() {
        document.querySelectorAll('.table-sort').forEach(button => {
            const indicator = button.querySelector('.sort-indicator');
            indicator.textContent = button.dataset.sort === sort ? (direction === 'asc' ? '▲' : '▼') : '';
            button.closest('th').setAttribute('aria-sort', button.dataset.sort === sort ? (direction === 'asc' ? 'ascending' : 'descending') : 'none');
        });
    }

    async function loadCoverage(targetPage = page) {
        const query = document.getElementById('coverageSearch').value.trim();
        const status = document.getElementById('coverageStatus').value;
        const params = new URLSearchParams({ page: String(targetPage), per_page: '50', status, sort, direction });
        const requestId = ++coverageRequest;
        if (query) params.set('q', query);
        try {
            const payload = await common.fetchJson(`/api/strategies/coverage?${params}`);
            if (requestId !== coverageRequest) return;
            page = payload.pagination.page;
            renderSummary(payload.coverage_summary || {});
            renderRows(payload.strategies || []);
            common.renderPagination(document.getElementById('coveragePagination'), payload.pagination, loadCoverage);
            updateSortIndicators();
            const activeStatus = document.getElementById('coverageStatus').value;
            document.querySelectorAll('.coverage-card').forEach(card => card.classList.toggle('active', card.dataset.filter === activeStatus));
        } catch (error) {
            if (requestId !== coverageRequest) return;
            StratScorerDOM.emptyTable(document.getElementById('coverageBody'), `Could not load coverage: ${error.message}`, 8, 'error');
        }
    }

    async function viewLatestJob(strategy) {
        try {
            const job = await common.fetchJson(`/api/backtest/jobs/latest?strategy=${encodeURIComponent(strategy)}`);
            window.location.assign(`/run/activity/${encodeURIComponent(job.id)}`);
        } catch (error) {
            window.alert(error.status === 404 ? `No jobs found for ${strategy}.` : `Could not load latest job: ${error.message}`);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.getElementById('coverageSearch').addEventListener('input', common.debounce(() => loadCoverage(1), 250));
        document.getElementById('coverageStatus').addEventListener('change', () => loadCoverage(1));
        document.getElementById('refreshCoverageButton').addEventListener('click', () => loadCoverage(page));
        document.querySelectorAll('.table-sort').forEach(button => button.addEventListener('click', () => {
            if (sort === button.dataset.sort) direction = direction === 'asc' ? 'desc' : 'asc';
            else { sort = button.dataset.sort; direction = 'asc'; }
            loadCoverage(1);
        }));
        loadCoverage(1);
    });
}());
