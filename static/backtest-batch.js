(function () {
    'use strict';

    const common = window.StratScorerBacktests;
    const config = window.BacktestsPage || {};
    const selected = new Set();
    const uploaded = new Set();
    let rows = [];
    let pagination = { page: 1, total_pages: 1, total: 0 };
    let nextLogStart = 0;
    let logItemId = null;
    let statusTimer = null;
    let logsTimer = null;
    let inventoryRequest = 0;
    let submissionInFlight = false;
    let batchRequest = null;
    let preselected = String(config.preselectedStrategy || '').trim();

    function canSelect(row) {
        return row.file_exists && row.selectable !== false;
    }

    function selectionSummary() {
        const label = document.getElementById('batchSelectionSummary');
        if (label) label.textContent = `${selected.size} selected`;
        const header = document.getElementById('selectAllBatchStrategies');
        if (!header) return;
        document.getElementById('batchModeControl').hidden = selected.size < 2;

        const button = document.getElementById('startBatchButton');
        button.disabled = submissionInFlight || !selected.size;
        button.setAttribute('aria-busy', String(submissionInFlight));
        button.textContent = submissionInFlight ? 'Submitting…'
            : selected.size > 1 ? 'Run batch backtest' : 'Run backtest';

        const selectable = rows.filter(canSelect);
        const count = selectable.filter(row => selected.has(row.name)).length;
        header.disabled = !selectable.length;
        header.checked = selectable.length > 0 && count === selectable.length;
        header.indeterminate = count > 0 && count < selectable.length;
    }

    function renderRows() {
        const body = document.getElementById('batchStrategiesBody');
        StratScorerDOM.clear(body);
        if (!rows.length) {
            StratScorerDOM.emptyTable(body, 'No strategies match these filters', 6, 'no-data');
            selectionSummary();
            return;
        }
        rows.forEach(strategy => {
            const row = body.insertRow();
            const checkboxCell = StratScorerDOM.cell(row, '');
            const checkbox = StratScorerDOM.element('input');
            checkbox.type = 'checkbox';
            checkbox.checked = selected.has(strategy.name);
            checkbox.disabled = !canSelect(strategy);
            if (checkbox.disabled) selected.delete(strategy.name);
            checkbox.setAttribute('aria-label', `Select ${strategy.name}`);
            if (strategy.availability_reason) checkbox.title = strategy.availability_reason;
            checkbox.addEventListener('change', () => {
                if (checkbox.checked) selected.add(strategy.name);
                else selected.delete(strategy.name);
                selectionSummary();
            });
            checkboxCell.appendChild(checkbox);
            const nameCell = StratScorerDOM.cell(row, strategy.name || '-');
            nameCell.appendChild(StratScorerDOM.element('div', {
                text: strategy.filename || 'Missing file',
                className: 'strategy-filename form-help'
            }));
            if (strategy.selectable === false) {
                row.classList.add('strategy-unavailable');
                nameCell.appendChild(StratScorerDOM.element('div', {
                    text: strategy.availability_reason || 'Cannot backtest this strategy.',
                    className: 'form-help error'
                }));
            }
            StratScorerDOM.cell(row, strategy.filename || 'Missing');
            const statusCell = StratScorerDOM.cell(row, '');
            statusCell.appendChild(common.badge(strategy.status));
            StratScorerDOM.cell(row, String(strategy.total_backtests || 0));
            StratScorerDOM.cell(row, String(strategy.failed_jobs || 0));
        });
        selectionSummary();
    }

    async function loadInventory(page = 1) {
        const body = document.getElementById('batchStrategiesBody');
        if (!body) return;
        const query = document.getElementById('batchStrategySearch').value.trim();
        const status = document.getElementById('batchStatusFilter').value;
        const params = new URLSearchParams({ page: String(page), per_page: '50', status, sort: 'name', direction: 'asc' });
        const requestId = ++inventoryRequest;
        if (query) params.set('q', query);
        try {
            const payload = await common.fetchJson(`/api/strategies/coverage?${params}`);
            if (requestId !== inventoryRequest) return;
            rows = payload.strategies || [];
            pagination = payload.pagination;
            if (preselected) {
                const match = rows.find(row => canSelect(row) &&
                    (row.name === preselected || row.filename === preselected));
                if (match) selected.add(match.name);
                preselected = '';
            }
            renderRows();
            common.renderPagination(document.getElementById('batchPagination'), pagination, loadInventory);
        } catch (error) {
            if (requestId !== inventoryRequest) return;
            StratScorerDOM.emptyTable(body, `Could not load strategies: ${error.message}`, 6, 'error');
        }
    }

    function renderUploadResults(results) {
        const wrap = document.getElementById('batchUploadResultsWrap');
        const body = document.getElementById('batchUploadResults');
        wrap.hidden = false;
        StratScorerDOM.clear(body);
        results.forEach(item => {
            const row = body.insertRow();
            StratScorerDOM.cell(row, item.filename || '-');
            StratScorerDOM.cell(row, item.class_name || '-');
            const statusCell = StratScorerDOM.cell(row, '');
            statusCell.appendChild(common.badge(item.success ? 'succeeded' : 'failed', item.status || 'unknown'));
            StratScorerDOM.cell(row, item.warning || item.error || item.message || '');
        });
    }

    async function uploadBatch() {
        const input = document.getElementById('batchStrategyFiles');
        const files = Array.from(input.files || []);
        if (!files.length) return;
        const summary = document.getElementById('batchUploadSummary');
        summary.textContent = `Uploading ${files.length} file(s)…`;
        const formData = new FormData();
        files.forEach(file => formData.append('files', file));
        try {
            const payload = await common.fetchJson('/api/strategies/upload-batch', { method: 'POST', body: formData });
            uploaded.clear();
            (payload.results || []).forEach(item => {
                if ((item.success || item.status === 'duplicate') && item.class_name) {
                    uploaded.add(item.class_name);
                    selected.add(item.class_name);
                }
            });
            renderUploadResults(payload.results || []);
            summary.textContent = `Uploaded ${payload.uploaded_count} of ${payload.total}. ${uploaded.size} usable strategies selected.`;
            if (uploaded.size) {
                preselected = '';
                document.getElementById('batchStrategySearch').value = '';
                document.getElementById('batchStatusFilter').value = 'all';
                renderRows();
            }
            await loadInventory(1);
        } catch (error) {
            summary.textContent = `Upload failed: ${error.message}`;
        } finally {
            input.value = '';
        }
    }

    async function selectNotTested() {
        const summary = document.getElementById('batchUploadSummary');
        summary.textContent = 'Selecting not-tested strategies…';
        try {
            const payload = await common.fetchJson('/api/strategies/coverage/names?status=not_tested');
            payload.names.forEach(name => selected.add(name));
            summary.textContent = `Selected ${payload.total} not-tested strategies.`;
            renderRows();
        } catch (error) {
            summary.textContent = `Could not select strategies: ${error.message}`;
        }
    }

    function chooseExistingAction(existing, timeframes) {
        const dialog = document.getElementById('existingBacktests');
        const intervals = [...new Set(existing.existing.map(row => row.timeframe || 'unknown'))];
        const count = existing.existing_count;
        document.getElementById('existingSummary').textContent =
            `${existing.strategy} has ${count} saved result${count === 1 ? '' : 's'} (${intervals.join(', ')}). ` +
            `New run: ${timeframes.join(', ') || 'all configured timeframes'}.`;
        // Escape must never reuse the previous choice.
        dialog.returnValue = 'cancel';
        return new Promise(resolve => {
            dialog.addEventListener('close', () => resolve(dialog.returnValue), { once: true });
            dialog.showModal();
        });
    }

    async function startBacktests() {
        if (submissionInFlight || !selected.size) return;
        const strategies = Array.from(selected);
        const timeframes = Array.from(document.querySelectorAll('input[name="timeframe"]:checked')).map(item => item.value);
        let mode = strategies.length === 1 ? 'add' : document.getElementById('batchMode').value;
        const status = document.getElementById('backtestSubmissionStatus');
        const isSingle = strategies.length === 1;
        const strategy = strategies[0];
        const requestOptions = { method: 'POST', headers: { 'Content-Type': 'application/json' } };
        const fallback = 'All configured timeframes. Informative strategies use their resolved interval.';
        if (isSingle && !timeframes.length &&
            !window.confirm('No timeframes are selected. ' + fallback + ' Continue?')) return;
        if (!isSingle && !window.confirm(`Run ${strategies.length} strategies sequentially?\nTimeframes: ${timeframes.join(', ') || fallback}\nMode: ${mode === 'add' ? 'Add results' : 'Skip already tested'}`)) return;

        submissionInFlight = true;
        selectionSummary();
        status.classList.remove('error');
        status.hidden = false;
        status.textContent = isSingle ? `Checking ${strategy}…` : 'Queueing batch…';
        let navigating = false;
        try {
            if (isSingle) {
                // Replacement affects every earlier result for this strategy.
                const existing = await common.fetchJson('/api/backtest/check', {
                    ...requestOptions,
                    body: JSON.stringify({ strategy, timeframes: [] })
                });
                if (existing.existing_count > 0) {
                    mode = await chooseExistingAction(existing, timeframes);
                    if (mode !== 'add' && mode !== 'overwrite') {
                        status.textContent = 'Backtest cancelled.';
                        return;
                    }
                }
                const request = { strategy, timeframes, mode };
                if (mode === 'overwrite') request.confirmed_result_ids = existing.existing.map(row => row.id);
                status.textContent = `Queueing ${strategy}…`;
                const result = await common.fetchJson('/api/backtest/start', {
                    ...requestOptions, body: JSON.stringify(request)
                });
                if (!result.job_id) throw new Error('The server did not return a job identifier');
                window.location.assign(`/run/activity/${encodeURIComponent(result.job_id)}`);
            } else {
                const signature = JSON.stringify({ strategies, timeframes, mode });
                if (batchRequest?.signature !== signature) {
                    const bytes = crypto.getRandomValues(new Uint8Array(16));
                    const id = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
                    batchRequest = { signature, id: 'batch-' + id };
                }
                const result = await common.fetchJson('/api/backtest/start-batch', {
                    ...requestOptions, body: JSON.stringify({ strategies, timeframes, mode, batch_id: batchRequest.id })
                });
                if (!result.batch_id) throw new Error('The server did not return a batch identifier');
                window.location.assign(`/run/batch/${encodeURIComponent(result.batch_id)}`);
            }
            navigating = true;
        } catch (error) {
            if (!isSingle && error.payload?.batch_id) {
                navigating = true;
                window.location.assign('/run/batch/' + encodeURIComponent(error.payload.batch_id));
                return;
            }
            const rejected = error.payload?.rejected || [];
            const details = rejected.map(item => `${item.strategy}: ${item.error}`).join(' ');
            status.textContent = `Could not start backtest: ${details || error.message}`;
            status.classList.add('error');
        } finally {
            if (!navigating) {
                submissionInFlight = false;
                selectionSummary();
            }
        }
    }

    function renderBatchStatus(payload) {
        const container = document.getElementById('batchStatusContent');
        StratScorerDOM.clear(container);
        const batch = payload.batch || {};
        const card = StratScorerDOM.element('div', { className: `status-item ${common.statusClass(batch.status)}` });
        card.appendChild(StratScorerDOM.element('h4', { text: batch.id || config.batchId }));
        const statusRow = StratScorerDOM.element('p');
        statusRow.append(StratScorerDOM.element('strong', { text: 'Status: ' }), common.badge(batch.status));
        card.appendChild(statusRow);
        common.appendDetail(card, 'Strategies processed', `${batch.progress_count || 0} of ${batch.total_count || 0}`);
        const units = payload.work_units || {};
        common.appendDetail(card, 'Backtests completed', `${units.completed || 0} of ${units.total || 0}`);
        common.appendDetail(card, 'Backtests running', units.running || 0);
        common.appendDetail(card, 'Backtests waiting', units.queued || 0);
        if (units.failed) common.appendDetail(card, 'Backtests failed', units.failed);
        if (units.estimated_remaining_seconds) {
            const [low, high] = units.estimated_remaining_seconds.map(seconds => Math.ceil(seconds / 60));
            common.appendDetail(card, 'Estimated time remaining', `${low}–${high} min`);
        }
        if (units.timed_out_items) common.appendDetail(card, 'Timed-out strategies', units.timed_out_items);
        const queue = payload.queue || {};
        if (queue.worker_count != null) {
            common.appendDetail(card, 'Workers', queue.worker_count === 1 ? '1 (serial execution)' : queue.worker_count);
            common.appendDetail(card, 'Queue depth', queue.depth);
        }
        common.appendDetail(card, 'Completed', batch.completed_count || 0);
        common.appendDetail(card, 'Failed', batch.failed_count || 0);
        common.appendDetail(card, 'Cut off', batch.cut_off_count || 0);
        common.appendDetail(card, 'Aborted', batch.aborted_count || 0);
        if (batch.status === 'enqueue_unknown') {
            common.appendDetail(card, 'Queue confirmation', 'Waiting for Redis verification. Do not start a second batch.');
        }
        if (batch.error_message) common.appendDetail(card, 'Error', batch.error_message);
        if (batch.canceled_at && !batch.completed_at) {
            common.appendDetail(card, 'Cancellation', 'Waiting for the active backtest to stop');
        } else if (['queued', 'started', 'running'].includes(batch.status)) {
            card.appendChild(common.button('Abort batch', 'btn-secondary', () => abortBatch(batch.id)));
        }
        container.appendChild(card);

        if ((payload.items || []).length) {
            const tableWrap = StratScorerDOM.element('div', { className: 'table-container batch-progress-table' });
            const table = StratScorerDOM.element('table');
            const head = table.createTHead().insertRow();
            [
                ['Strategy', 'batch-strategy-col'],
                ['Status', 'batch-status-col'],
                ['Results', 'batch-results-col'],
                ['Details', 'batch-error-col'],
            ].forEach(([label, className]) => StratScorerDOM.cell(head, label).classList.add(className));
            const body = table.createTBody();
            payload.items.forEach(item => {
                const row = body.insertRow();
                StratScorerDOM.cell(row, item.strategy_name || '-').classList.add('batch-strategy-col');
                const itemStatus = StratScorerDOM.cell(row, '');
                itemStatus.classList.add('batch-status-col');
                itemStatus.appendChild(common.badge(item.status));
                if (item.current_timeframe) {
                    common.appendDetail(itemStatus, 'Current timeframe', item.current_timeframe);
                }
                const results = StratScorerDOM.cell(row, '');
                results.classList.add('batch-results-col');
                renderBatchResultLinks(results, item);
                const details = StratScorerDOM.cell(row, item.error_message || '');
                details.classList.add('batch-error-col');
                if (item.last_activity) common.appendDetail(details, 'Last log output', common.formatDate(item.last_activity));
                if (item.started_at && !item.completed_at) {
                    const started = Date.parse(item.started_at.replace(' ', 'T') + 'Z');
                    if (Number.isFinite(started)) {
                        const elapsed = Math.max(0, Math.floor((Date.now() - started) / 1000));
                        common.appendDetail(details, 'Elapsed', `${Math.floor(elapsed / 60)} min`);
                        if (item.timeout_seconds > 0) {
                            const remaining = Math.max(0, item.timeout_seconds - elapsed);
                            common.appendDetail(details, 'Timeout budget', `${Math.floor(remaining / 60)} min left`);
                        }
                    }
                }
                if (item.process?.state === 'active') {
                    common.appendDetail(details, 'Freqtrade process', `PID ${item.process.pid}`);
                    common.appendDetail(details, 'Average CPU use', `${item.process.average_cpu_percent}%`);
                    if (item.completed_at) common.appendDetail(details, 'Termination', 'Process still running');
                } else if (item.process?.state === 'orphaned') {
                    common.appendDetail(details, 'Freqtrade process', 'Worker exited; process is still active');
                }
                if (item.rq_job_id) details.appendChild(common.button('View logs', 'btn-secondary', () => selectLogs(item.id)));
                if (!batch.canceled_at && ['failed', 'cut_off'].includes(item.status)) {
                    details.appendChild(common.button('Retry incomplete timeframes', 'btn-secondary', () => retryItem(item.id)));
                }
            });
            tableWrap.appendChild(table);
            container.appendChild(tableWrap);
        }
    }

    function renderBatchResultLinks(cell, item) {
        const resultRows = Array.isArray(item.results) && item.results.length
            ? item.results
            : (item.result_ids || []).map(id => ({ id, timeframe: null }));
        if (!resultRows.length) {
            cell.textContent = '-';
            return;
        }

        const list = StratScorerDOM.element('div', { className: 'batch-result-list' });
        resultRows.forEach(result => {
            const row = StratScorerDOM.element('div', { className: 'batch-result-row' });
            row.appendChild(StratScorerDOM.element('span', {
                className: 'batch-result-timeframe',
                text: result.timeframe || 'Result',
            }));
            row.appendChild(StratScorerDOM.resultLink(result.id));
            list.appendChild(row);
        });
        cell.appendChild(list);
    }

    async function loadBatchStatus() {
        try {
            const payload = await common.fetchJson(`/api/backtest/batch/${encodeURIComponent(config.batchId)}`);
            renderBatchStatus(payload);
            if (['completed', 'completed_with_errors', 'failed', 'aborted', 'cut_off'].includes(payload.batch.status)) {
                window.clearInterval(statusTimer);
                statusTimer = null;
                window.setTimeout(() => {
                    loadBatchLogs();
                    window.clearInterval(logsTimer);
                    logsTimer = null;
                }, 500);
            }
        } catch (error) {
            document.getElementById('batchStatusContent').textContent = `Could not load batch: ${error.message}`;
        }
    }

    async function loadBatchLogs() {
        try {
            const itemId = logItemId;
            const itemQuery = itemId === null ? '' : `&item_id=${encodeURIComponent(itemId)}`;
            const payload = await common.fetchJson(`/api/backtest/batch/${encodeURIComponent(config.batchId)}/logs?start=${nextLogStart}${itemQuery}`);
            if (itemId !== logItemId) return;
            const content = document.getElementById('batchLogsContent');
            const scroll = document.getElementById('batchLogsContainer');
            const nearBottom = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 50;
            (payload.logs || []).forEach(line => { content.textContent += `${line}\n`; });
            nextLogStart = payload.next_start || nextLogStart;
            if (nearBottom) scroll.scrollTop = scroll.scrollHeight;
        } catch (_error) {
            // Status remains useful if logs are temporarily unavailable.
        }
    }

    function selectLogs(itemId) {
        logItemId = itemId;
        nextLogStart = 0;
        document.getElementById('batchLogsContent').textContent = '';
        document.getElementById('batchLogsTitle').textContent = itemId === null ? 'Batch logs' : `Strategy item ${itemId} logs`;
        loadBatchLogs();
    }

    async function retryItem(itemId) {
        try {
            await common.fetchJson(`/api/backtest/batch/${encodeURIComponent(config.batchId)}/items/${itemId}/retry`, { method: 'POST' });
            selectLogs(itemId);
            if (!statusTimer) statusTimer = window.setInterval(loadBatchStatus, 3000);
            if (!logsTimer) logsTimer = window.setInterval(loadBatchLogs, 1000);
            await loadBatchStatus();
        } catch (error) {
            window.alert(`Could not retry item: ${error.message}`);
        }
    }

    async function abortBatch(batchId) {
        if (!window.confirm(`Abort ${batchId}?`)) return;
        try {
            await common.fetchJson(`/api/backtest/batch/${encodeURIComponent(batchId)}/abort`, { method: 'POST' });
            await loadBatchStatus();
        } catch (error) {
            window.alert(`Could not abort batch: ${error.message}`);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (config.batchId) {
            document.getElementById('showBatchLogs').addEventListener('click', () => selectLogs(null));
            loadBatchStatus();
            loadBatchLogs();
            statusTimer = window.setInterval(() => { if (!document.hidden) loadBatchStatus(); }, 3000);
            logsTimer = window.setInterval(() => { if (!document.hidden) loadBatchLogs(); }, 1000);
            window.addEventListener('beforeunload', () => {
                window.clearInterval(statusTimer);
                window.clearInterval(logsTimer);
            });
            return;
        }

        document.getElementById('batchStrategyFiles').addEventListener('change', uploadBatch);
        document.getElementById('uploadBatchButton').addEventListener('click', () => document.getElementById('batchStrategyFiles').click());
        document.getElementById('selectUploadedButton').addEventListener('click', () => {
            uploaded.forEach(name => selected.add(name));
            document.getElementById('batchUploadSummary').textContent = uploaded.size ? `Selected ${uploaded.size} uploaded strategies.` : 'No uploaded strategies are available.';
            renderRows();
        });
        document.getElementById('selectNotTestedButton').addEventListener('click', selectNotTested);
        document.getElementById('clearBatchButton').addEventListener('click', () => { selected.clear(); renderRows(); });
        document.getElementById('selectAllBatchStrategies').addEventListener('change', event => {
            rows.filter(canSelect).forEach(row => {
                if (event.target.checked) selected.add(row.name); else selected.delete(row.name);
            });
            renderRows();
        });
        const search = document.getElementById('batchStrategySearch');
        search.value = preselected;
        const refreshSearch = common.debounce(() => loadInventory(1), 250);
        search.addEventListener('input', () => {
            preselected = '';
            inventoryRequest++;
            refreshSearch();
        });
        document.getElementById('batchStatusFilter').addEventListener('change', () => loadInventory(1));
        document.querySelectorAll('[data-timeframes]').forEach(button => button.addEventListener('click', () => {
            const checked = button.dataset.timeframes === 'all';
            document.querySelectorAll('input[name="timeframe"]').forEach(item => { item.checked = checked; });
        }));
        document.getElementById('startBatchButton').addEventListener('click', startBacktests);
        loadInventory(1);
    });
}());
