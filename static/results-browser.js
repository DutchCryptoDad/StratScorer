(() => {
    'use strict';
    const state = {page: 1, totalPages: 1, sort: 'run_date', direction: 'desc'};
    const form = document.getElementById('resultsFilters');
    const body = document.getElementById('resultsBody');
    if (!form || !body) return;
    const number = value => value == null ? 'N/A' : Number(value).toFixed(2);
    const percent = value => value == null ? 'N/A' : `${(Number(value) * 100).toFixed(2)}%`;
    const date = value => value ? new Date(value).toLocaleString('en-GB') : 'N/A';
    const sortButtons = Array.from(document.querySelectorAll('.table-sort'));
    let requestId = 0;

    function readLocation() {
        const params = new URLSearchParams(window.location.search);
        form.reset();
        form.elements.q.value = params.get('q') || '';
        form.elements.favorites.checked = params.get('favorites') === '1';
        for (const name of ['timeframe', 'per_page']) {
            const field = form.elements[name];
            const value = params.get(name);
            if (Array.from(field.options).some(option => option.value === value)) field.value = value;
        }
        const page = Number(params.get('page'));
        state.page = Number.isSafeInteger(page) && page > 0 ? page : 1;
        const sort = params.get('sort') === 'score' ? 'overall' : params.get('sort');
        state.sort = sortButtons.some(button => button.dataset.sort === sort) ? sort : 'run_date';
        state.direction = params.get('direction') === 'asc' ? 'asc' : 'desc';
    }

    function parameters() {
        const params = new URLSearchParams();
        const query = form.elements.q.value.trim();
        const timeframe = form.elements.timeframe.value;
        const pageSize = form.elements.per_page.value;
        if (query) params.set('q', query);
        if (timeframe) params.set('timeframe', timeframe);
        if (form.elements.favorites.checked) params.set('favorites', '1');
        if (pageSize !== '50') params.set('per_page', pageSize);
        if (state.page !== 1) params.set('page', state.page);
        if (state.sort !== 'run_date') params.set('sort', state.sort);
        if (state.direction !== 'desc') params.set('direction', state.direction);
        return params;
    }

    function setLocation(params, replace = false) {
        const query = params.toString();
        const url = window.location.pathname + (query ? `?${query}` : '');
        if (url === window.location.pathname + window.location.search) return;
        if (replace) window.history.replaceState(null, '', url);
        else window.history.pushState(null, '', url);
    }

    async function fetchResults(params) {
        const response = await fetch(`/api/results?${params}`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Unable to load results');
        return data;
    }

    async function load(id, params) {
        StratScorerDOM.emptyTable(body, 'Loading results…', 11, 'loading');
        let data = await fetchResults(params);
        if (id !== requestId) return;
        if (data.page > data.total_pages) {
            state.page = data.total_pages;
            if (state.page === 1) params.delete('page');
            else params.set('page', state.page);
            setLocation(params, true);
            data = await fetchResults(params);
            if (id !== requestId) return;
        }
        const query = params.toString();
        StratScorerDOM.clear(body);
        data.results.forEach(result => {
            const row = body.insertRow();
            StratScorerDOM.cell(row, result.id); StratScorerDOM.cell(row, date(result.run_date));
            const strategy = StratScorerDOM.cell(row, result.strategy_name || 'N/A', 'overview-strategy'); strategy.title = result.strategy_name || '';
            StratScorerDOM.cell(row, result.timeframe || 'N/A');
            ScorePreview.createOverallCell(row, result);
            StratScorerDOM.cell(row, result.total_trades || 0);
            StratScorerDOM.cell(row, percent(result.winrate), result.winrate > 0.5 ? 'positive' : 'negative');
            StratScorerDOM.cell(row, `${number(result.profit_total_pct)}%`, result.profit_total_pct > 0 ? 'positive' : 'negative');
            StratScorerScore.ratioCell(row, result, 'sharpe', number);
            StratScorerDOM.cell(row, percent(result.max_drawdown_account), 'negative');
            const action = StratScorerDOM.cell(row, '', 'result-row-actions');
            action.appendChild(StratScorerComparison.checkbox(result));
            const favorite = StratScorerFavorites.button(result, () => {
                if (new URLSearchParams(window.location.search).get('favorites') === '1') restoreResults();
            });
            if (favorite) action.appendChild(favorite);
            const link = StratScorerDOM.resultLink(result.id);
            if (query && link.href) link.search = query;
            action.appendChild(link);
        });
        if (!data.results.length) StratScorerDOM.emptyTable(body, 'No results match these filters.', 11);
        state.totalPages = data.total_pages;
        document.getElementById('resultsStatus').textContent = `${data.total} matching results; showing ${data.results.length}.`;
        document.getElementById('resultsPageLabel').textContent = `Page ${data.page} of ${data.total_pages}`;
        document.getElementById('resultsPrevious').disabled = data.page <= 1; document.getElementById('resultsNext').disabled = data.page >= data.total_pages;
    }
    async function safeLoad(updateLocation = false) {
        const id = ++requestId;
        const params = parameters();
        if (updateLocation) setLocation(params);
        try {
            await load(id, params);
        } catch (error) {
            if (id !== requestId) return;
            StratScorerDOM.emptyTable(body, error.message, 11, 'error');
            document.getElementById('resultsStatus').textContent = error.message;
        }
    }

    form.addEventListener('submit', event => { event.preventDefault(); state.page = 1; safeLoad(true); });
    form.elements.favorites.addEventListener('change', () => { state.page = 1; safeLoad(true); });
    document.getElementById('clearResultsFilters').addEventListener('click', () => {
        form.reset();
        Object.assign(state, {page: 1, sort: 'run_date', direction: 'desc'});
        safeLoad(true);
    });
    document.getElementById('resultsPrevious').addEventListener('click', () => { if (state.page > 1) { state.page--; safeLoad(true); }});
    document.getElementById('resultsNext').addEventListener('click', () => { if (state.page < state.totalPages) { state.page++; safeLoad(true); }});
    sortButtons.forEach(button => button.addEventListener('click', () => { const next = button.dataset.sort; state.direction = state.sort === next && state.direction === 'desc' ? 'asc' : 'desc'; state.sort = next; state.page = 1; safeLoad(true); }));
    function restoreResults() {
        readLocation();
        safeLoad();
    }

    window.addEventListener('popstate', restoreResults);
    window.addEventListener('pageshow', event => {
        if (event.persisted) restoreResults();
    });
    restoreResults();
})();
