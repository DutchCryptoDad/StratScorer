(() => {
    'use strict';
    const state = {page: 1, totalPages: 1, rows: [], selected: new Set(), excluded: new Set(), allMatching: false, matchingTotal: 0, preview: null};
    const form = document.getElementById('manageFilters'); const body = document.getElementById('manageResultsBody');
    const status = document.getElementById('selectionStatus'); const previewButton = document.getElementById('previewCleanup'); const previewPanel = document.getElementById('cleanupPreview');
    const grade = result => result.score_presentation?.display_text?.split(' ')[0] || result.score_grade || 'N/A';
    function filters() {
        const data = new FormData(form); const values = {};
        for (const [key, value] of data.entries()) { if (!value) continue; if (key === 'grade') (values.grades ||= []).push(value); else if (key !== 'per_page') values[key] = value; }
        return values;
    }
    function params() {
        const value = new URLSearchParams(); const current = filters();
        Object.entries(current).forEach(([key, item]) => Array.isArray(item) ? item.forEach(v => value.append('grade', v)) : value.set(key, item));
        value.set('page', state.page); value.set('per_page', new FormData(form).get('per_page') || '50'); return value;
    }
    function selectedCount() { return state.allMatching ? Math.max(0, state.matchingTotal - state.excluded.size) : state.selected.size; }
    function isSelected(id) { return state.allMatching ? !state.excluded.has(id) : state.selected.has(id); }
    function updateSelection() {
        status.textContent = state.allMatching ? `${selectedCount()} matching results selected (${state.excluded.size} excluded)` : `${selectedCount()} results selected`;
        previewButton.disabled = selectedCount() === 0; previewPanel.hidden = true; state.preview = null;
    }
    async function load() {
        StratScorerDOM.emptyTable(body, 'Loading results…', 9, 'loading');
        const response = await fetch(`/api/results?${params()}`); const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Unable to load results');
        state.rows = data.results; state.totalPages = data.total_pages; state.matchingTotal = data.total;
        StratScorerDOM.clear(body);
        data.results.forEach(result => {
            const row = body.insertRow(); const selectCell = StratScorerDOM.cell(row, ''); const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.checked = isSelected(result.id); checkbox.setAttribute('aria-label', `Select ${result.strategy_name} ${result.timeframe}`);
            checkbox.addEventListener('change', () => { if (state.allMatching) checkbox.checked ? state.excluded.delete(result.id) : state.excluded.add(result.id); else checkbox.checked ? state.selected.add(result.id) : state.selected.delete(result.id); updateSelection(); }); selectCell.appendChild(checkbox);
            StratScorerDOM.cell(row, result.id); StratScorerDOM.cell(row, result.run_date ? new Date(result.run_date).toLocaleDateString('en-GB') : 'N/A'); StratScorerDOM.cell(row, result.strategy_name); StratScorerDOM.cell(row, result.timeframe || 'N/A');
            StratScorerDOM.cell(row, grade(result)); StratScorerDOM.cell(row, result.performance_score == null ? 'N/A' : Number(result.performance_score).toFixed(2)); StratScorerDOM.cell(row, result.profit_total_pct == null ? 'N/A' : `${Number(result.profit_total_pct).toFixed(2)}%`); StratScorerDOM.cell(row, result.effective_market_type || 'unknown');
        });
        if (!data.results.length) StratScorerDOM.emptyTable(body, 'No results match these filters.', 9);
        document.getElementById('managePageLabel').textContent = `Page ${data.page} of ${data.total_pages} · ${data.total} results`; document.getElementById('managePrevious').disabled = data.page <= 1; document.getElementById('manageNext').disabled = data.page >= data.total_pages; updateSelection();
    }
    async function safeLoad() { try { await load(); } catch (error) { StratScorerDOM.emptyTable(body, error.message, 9, 'error'); } }
    function resetSelection() { state.selected.clear(); state.excluded.clear(); state.allMatching = false; updateSelection(); }
    form.addEventListener('submit', event => { event.preventDefault(); state.page = 1; resetSelection(); safeLoad(); });
    document.getElementById('dOrWorse').addEventListener('click', () => { form.querySelectorAll('[name="grade"]').forEach(input => { input.checked = ['D','F','F*'].includes(input.value); }); state.page = 1; resetSelection(); safeLoad(); });
    document.getElementById('selectPage').addEventListener('click', () => { state.rows.forEach(row => state.allMatching ? state.excluded.delete(row.id) : state.selected.add(row.id)); updateSelection(); safeLoad(); });
    document.getElementById('selectMatching').addEventListener('click', () => { state.allMatching = true; state.selected.clear(); state.excluded.clear(); updateSelection(); safeLoad(); });
    document.getElementById('clearSelection').addEventListener('click', () => { resetSelection(); safeLoad(); });
    document.getElementById('expandStrategies').addEventListener('click', async () => { if (state.allMatching || !state.selected.size) return; const response = await fetch('/api/results/selection/expand', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({result_ids:[...state.selected]})}); const data = await response.json(); if (!response.ok) return alert(data.error); state.selected = new Set(data.result_ids); updateSelection(); safeLoad(); });
    document.getElementById('managePrevious').addEventListener('click', () => { if (state.page > 1) { state.page--; safeLoad(); }}); document.getElementById('manageNext').addEventListener('click', () => { if (state.page < state.totalPages) { state.page++; safeLoad(); }});
    function line(label, value) { const p = document.createElement('p'); const strong = document.createElement('strong'); strong.textContent = `${label}: `; p.append(strong, document.createTextNode(String(value))); return p; }
    previewButton.addEventListener('click', async () => {
        previewButton.disabled = true; previewButton.textContent = 'Building exact preview…';
        const payload = {retire_sources: document.getElementById('retireSources').checked}; if (state.allMatching) { payload.filters = filters(); payload.excluded_ids = [...state.excluded]; } else payload.result_ids = [...state.selected];
        try {
            const response = await fetch('/api/results/cleanup/preview', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)}); const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Preview failed'); state.preview = data; renderPreview(data);
        } catch (error) { alert(error.message); }
        finally { previewButton.disabled = selectedCount() === 0; previewButton.textContent = 'Preview cleanup'; }
    });
    function renderPreview(data) {
        StratScorerDOM.clear(previewPanel); previewPanel.hidden = false; previewPanel.appendChild(StratScorerDOM.element('h3', {text:'Exact cleanup preview'}));
        previewPanel.append(line('Results', data.result_count), line('Strategies', data.strategy_count), line('Dependent rows', Object.values(data.dependencies).reduce((a,b)=>a+b,0)), line('Eligible tracked bytes', data.eligible_bytes.toLocaleString()), line('Terminal jobs removed', data.terminal_jobs.length), line('Partial jobs retained', data.partial_jobs_retained.length), line('Shared or unsafe artifacts retained', data.artifacts.filter(item=>!item.eligible).length));
        const eligibleSources = data.source_retirement.filter(item=>item.eligible).length; previewPanel.append(line('Eligible active sources to retire', data.retire_sources ? eligibleSources : 0));
        const details = document.createElement('details'); const summary = document.createElement('summary'); summary.textContent = 'Review exact records and files'; details.appendChild(summary);
        const exact = document.createElement('pre'); exact.className = 'code-output'; exact.textContent = JSON.stringify({
            results: data.results,
            dependencies: data.dependencies,
            artifacts: data.artifacts,
            terminal_jobs: data.terminal_jobs,
            partial_jobs_retained: data.partial_jobs_retained,
            source_retirement: data.source_retirement
        }, null, 2); details.appendChild(exact); previewPanel.appendChild(details);
        if (data.active_blockers.length) previewPanel.appendChild(StratScorerDOM.element('p', {className:'alert alert-error', text:`Blocked: ${data.active_blockers.length} active job or batch item(s).` }));
        const confirmation = StratScorerDOM.element('div', {className:'cleanup-confirmation'});
        confirmation.appendChild(StratScorerDOM.element('h4', {text:'Final confirmation required'}));
        confirmation.appendChild(StratScorerDOM.element('p', {text:'Type the phrase below exactly. Do not include quotation marks.'}));
        confirmation.appendChild(StratScorerDOM.element('code', {className:'cleanup-confirmation-phrase', text:data.confirmation_phrase}));
        const label = document.createElement('label'); label.htmlFor = 'cleanupConfirmation'; label.textContent = 'Confirmation phrase';
        const input = document.createElement('input'); input.id = 'cleanupConfirmation'; input.autocomplete = 'off'; input.spellcheck = false; input.placeholder = data.confirmation_phrase; input.setAttribute('aria-describedby', 'cleanupConfirmationHelp');
        label.appendChild(input); confirmation.appendChild(label);
        const help = StratScorerDOM.element('p', {className:'cleanup-confirmation-help', text:'The delete button becomes available when the phrase matches.'}); help.id = 'cleanupConfirmationHelp'; help.setAttribute('role', 'status'); help.setAttribute('aria-live', 'polite'); confirmation.appendChild(help);
        const execute = StratScorerDOM.element('button', {className:'btn-danger cleanup-confirmation-submit', text:'Delete previewed results'}); execute.type = 'button'; execute.disabled = true;
        input.addEventListener('input', () => { const matches = input.value === data.confirmation_phrase; execute.disabled = !matches || data.active_blockers.length > 0; help.textContent = matches ? 'Phrase matches. Review the impact once more before deleting.' : 'The phrase must match exactly, including capitals and spaces.'; help.classList.toggle('matches', matches); });
        execute.addEventListener('click', () => executeCleanup(input.value, execute)); confirmation.appendChild(execute); previewPanel.appendChild(confirmation); previewPanel.scrollIntoView({behavior:'smooth', block:'start'}); input.focus({preventScroll:true});
    }
    async function executeCleanup(confirmation, button) {
        button.disabled = true; button.textContent = 'Cleaning…';
        const response = await fetch('/api/results/cleanup', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({operation_id:state.preview.operation_id, confirmation})}); const data = await response.json();
        if (!response.ok) { button.disabled = false; button.textContent = 'Delete previewed results'; return alert(data.error || 'Cleanup failed'); }
        const outcome = `${data.status}; ${data.deleted_result_ids.length} results deleted, ${data.removed_artifacts.length} files removed, ${data.errors.length} errors`;
        resetSelection(); await safeLoad();
        StratScorerDOM.clear(previewPanel); previewPanel.hidden = false;
        previewPanel.appendChild(StratScorerDOM.element('h3', {text: 'Cleanup completed'}));
        previewPanel.appendChild(line('Outcome', outcome));
        previewPanel.appendChild(line('Operation ID', data.operation_id));
    }
    safeLoad();
})();
