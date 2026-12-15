(function () {
    'use strict';

    const common = window.StratScorerBacktests;
    const config = window.BacktestsPage || {};
    const selected = new Set();
    let currentJobs = [];
    let currentPage = 1;
    let nextLogStart = 0;
    let statusTimer = null;
    let logsTimer = null;
    let jobsRequest = 0;
    let activeJob = null;
    const terminalStatuses = ['completed', 'failed', 'aborted', 'canceled', 'cut_off'];

    function timeframeLabel(job) {
        const requested = job.timeframe || 'All';
        const resolved = job.informative_timeframe;
        return resolved && resolved !== requested
            ? requested + ' → ' + resolved + ' (informative strategy)'
            : requested;
    }

    function syncJobSelection() {
        const deletable = currentJobs.filter(job => !['batch', 'batch_item'].includes(job.activity_type) && !['queued', 'started'].includes(job.status));
        const selectedVisible = deletable.filter(job => selected.has(String(job.id))).length;
        const header = document.getElementById('selectAllJobs');
        header.disabled = !deletable.length;
        header.checked = deletable.length > 0 && selectedVisible === deletable.length;
        header.indeterminate = selectedVisible > 0 && selectedVisible < deletable.length;
        document.getElementById('deleteJobsBtn').disabled = selected.size === 0;
    }

    function renderJobs() {
        const body = document.getElementById('jobsBody');
        StratScorerDOM.clear(body);
        if (!currentJobs.length) {
            StratScorerDOM.emptyTable(body, 'No jobs match these filters', 8, 'no-data');
            syncJobSelection();
            return;
        }
        const visibleIds = new Set(currentJobs.map(job => String(job.id)));
        Array.from(selected).forEach(id => { if (!visibleIds.has(id)) selected.delete(id); });

        currentJobs.forEach(job => {
            const row = body.insertRow();
            const isBatch = job.activity_type === 'batch' || job.activity_type === 'batch_item';
            const canDelete = !isBatch && !['queued', 'started'].includes(job.status);
            const checkboxCell = StratScorerDOM.cell(row, '');
            const checkbox = StratScorerDOM.element('input', { className: 'job-checkbox' });
            checkbox.type = 'checkbox';
            checkbox.disabled = !canDelete;
            checkbox.checked = selected.has(String(job.id));
            checkbox.setAttribute('aria-label', `Select job ${job.id}`);
            checkbox.addEventListener('change', () => {
                if (checkbox.checked) selected.add(String(job.id)); else selected.delete(String(job.id));
                syncJobSelection();
            });
            checkboxCell.appendChild(checkbox);
            const idCell = StratScorerDOM.cell(row, '');
            idCell.appendChild(StratScorerDOM.element('code', { text: `${String(job.id).slice(0, 8)}…` }));
            StratScorerDOM.cell(row, job.strategy_name || '-');
            StratScorerDOM.cell(row, timeframeLabel(job));
            const statusCell = StratScorerDOM.cell(row, '');
            statusCell.appendChild(common.badge(job.status));
            StratScorerDOM.cell(row, common.formatDate(job.created_at));
            StratScorerDOM.cell(row, job.error_message || '-');
            const actionCell = StratScorerDOM.cell(row, '');
            const view = StratScorerDOM.element('a', { text: 'View', className: 'btn-detail' });
            view.href = isBatch
                ? `/run/batch/${encodeURIComponent(job.batch_id || job.id)}`
                : `/run/activity/${encodeURIComponent(job.id)}`;
            actionCell.appendChild(view);
        });
        syncJobSelection();
    }

    async function loadJobs(page = currentPage) {
        const query = document.getElementById('jobsSearch').value.trim();
        const status = document.getElementById('jobsStatusFilter').value;
        const params = new URLSearchParams({ page: String(page), limit: '20' });
        const requestId = ++jobsRequest;
        if (query) params.set('q', query);
        if (status) params.set('status', status);
        try {
            const payload = await common.fetchJson(`/api/backtest/jobs?${params}`);
            if (requestId !== jobsRequest) return;
            currentPage = payload.page;
            currentJobs = payload.jobs || [];
            renderJobs();
            common.renderPagination(document.getElementById('jobsPagination'), {
                page: payload.page, total_pages: payload.total_pages, total: payload.total
            }, loadJobs);
        } catch (error) {
            if (requestId !== jobsRequest) return;
            StratScorerDOM.emptyTable(document.getElementById('jobsBody'), `Could not load jobs: ${error.message}`, 8, 'error');
        }
    }

    async function loadQueueStatus() {
        const container = document.getElementById('queueStatus');
        try {
            const status = await common.fetchJson('/api/queue/status');
            StratScorerDOM.clear(container);
            container.append(
                common.badge('queued', `Queued: ${status.queued_jobs}`),
                common.badge('started', `Running: ${status.started_jobs}`),
                common.badge('completed', `Completed: ${status.finished_jobs}`),
                common.badge('failed', `Failed: ${status.failed_jobs}`)
            );
        } catch (error) {
            container.textContent = `Queue unavailable: ${error.message}`;
        }
    }

    function renderJobStatus(job) {
        const container = document.getElementById('statusContent');
        StratScorerDOM.clear(container);
        const card = StratScorerDOM.element('div', { className: `status-item ${common.statusClass(job.status)}` });
        card.appendChild(StratScorerDOM.element('h4', { text: `Job ${job.job_id || config.jobId}` }));
        const statusRow = StratScorerDOM.element('p');
        statusRow.append(StratScorerDOM.element('strong', { text: 'Status: ' }), common.badge(job.status));
        card.appendChild(statusRow);
        common.appendDetail(card, 'Strategy', job.strategy_name);
        common.appendDetail(card, 'Timeframe', timeframeLabel(job));
        common.appendDetail(card, 'Created', common.formatDate(job.created_at));
        if (job.started_at) common.appendDetail(card, 'Started', common.formatDate(job.started_at));
        if (job.completed_at) common.appendDetail(card, 'Completed', common.formatDate(job.completed_at));
        if (job.error_message) common.appendDetail(card, 'Error', job.error_message);
        if (job.cancellation_pending) common.appendDetail(card, 'Cancellation', 'Waiting for Freqtrade to stop');
        if (job.queue?.position != null) common.appendDetail(card, 'Queue position', job.queue.position + 1);
        if (job.queue?.running_job_ids?.length) {
            common.appendDetail(card, 'Running jobs', job.queue.running_job_ids.join(', '));
        }
        if (job.result_id) {
            const result = StratScorerDOM.element('p');
            result.append(StratScorerDOM.element('strong', { text: 'Result: ' }), StratScorerDOM.resultLink(job.result_id));
            card.appendChild(result);
        }
        if (!job.cancellation_pending && ['queued', 'started'].includes(job.status)) {
            card.appendChild(common.button('Abort job', 'btn-secondary', abortCurrentJob));
        }
        container.appendChild(card);
    }

    function formatDuration(seconds) {
        const total = Math.max(0, Math.floor(seconds));
        const minutes = Math.floor(total / 60) % 60;
        const secondsPart = String(total % 60).padStart(2, '0');
        const hours = Math.floor(total / 3600);
        return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${secondsPart}` : `${minutes}:${secondsPart}`;
    }

    function utcTimestamp(value) {
        if (!value) return NaN;
        const timestamp = value.replace(' ', 'T');
        return Date.parse(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(timestamp) ? timestamp : `${timestamp}Z`);
    }

    function updateProgressClocks() {
        if (!activeJob) return;

        const job = activeJob;
        const terminal = terminalStatuses.includes(job.status);
        const progress = job.progress;
        const start = utcTimestamp(job.started_at);
        const end = terminal ? utcTimestamp(job.completed_at) : Date.now();
        document.getElementById('jobElapsed').textContent =
            Number.isFinite(end - start) ? formatDuration((end - start) / 1000) : '—';

        let remainingLabel = '—';
        if (job.status === 'completed') {
            remainingLabel = formatDuration(0);
        } else if (job.status === 'started') {
            const durations = Object.values(progress.durations_seconds);
            const unfinished = progress.planned_timeframes.length - progress.completed_timeframes.length;
            const elapsed = progress.current_started_epoch
                ? Math.max(0, Date.now() / 1000 - progress.current_started_epoch) : 0;
            const mean = durations.reduce((sum, duration) => sum + duration, 0) / durations.length;
            const historical = progress.historical_duration_seconds;
            const remaining = durations.length ? mean * unfinished - elapsed
                : historical - (end - start) / 1000;
            if (unfinished <= 0) remainingLabel = 'Finalizing…';
            else if (!durations.length && !historical) remainingLabel = 'Waiting for first completed timeframe';
            else if (!Number.isFinite(remaining) || remaining <= 0) remainingLabel = 'Re-estimating…';
            else remainingLabel = `≈ ${formatDuration(Math.ceil(remaining))}${durations.length ? '' : ' (previous run)'}`;
        }
        document.getElementById('jobRemaining').textContent = remainingLabel;
    }

    function renderProgress(job) {
        const progress = job.progress;
        if (!progress?.planned_timeframes?.length) return;
        activeJob = job;

        const completed = new Set(progress.completed_timeframes);
        const total = progress.planned_timeframes.length;
        const terminal = terminalStatuses.includes(job.status);
        const list = document.getElementById('jobTimeframes');
        StratScorerDOM.clear(list);
        for (const timeframe of progress.planned_timeframes) {
            let state = 'waiting';
            let label = terminal ? 'Not run' : 'Waiting';
            if (completed.has(timeframe)) {
                state = 'done';
                label = 'Done';
            } else if (progress.current_timeframe === timeframe) {
                state = terminal ? 'problem' : 'running';
                label = terminal
                    ? (job.status === 'failed' ? 'Failed' : 'Stopped')
                    : 'Running';
            }
            const item = StratScorerDOM.element('li', { className: `timeframe-step timeframe-${state}` });
            const dot = StratScorerDOM.element('span', { className: 'timeframe-dot' });
            dot.setAttribute('aria-hidden', 'true');
            item.append(dot, StratScorerDOM.element('strong', { text: timeframe }),
                StratScorerDOM.element('span', { text: label }));
            list.appendChild(item);
        }

        const done = progress.planned_timeframes.filter(timeframe => completed.has(timeframe)).length;
        document.getElementById('jobProgressCount').textContent = `${done} / ${total} timeframes completed`;
        const bar = document.getElementById('jobProgressBar');
        bar.max = total;
        bar.value = done;
        document.getElementById('jobProgress').hidden = false;
        updateProgressClocks();
    }

    async function loadJobStatus() {
        try {
            const job = await common.fetchJson(`/api/backtest/status/${encodeURIComponent(config.jobId)}`);
            renderJobStatus(job);
            renderProgress(job);
            if (terminalStatuses.includes(job.status)) {
                window.clearInterval(statusTimer);
                statusTimer = null;
                window.setTimeout(() => {
                    loadJobLogs();
                    window.clearInterval(logsTimer);
                    logsTimer = null;
                }, 500);
                loadJobs();
            }
        } catch (error) {
            document.getElementById('statusContent').textContent = `Could not load job: ${error.message}`;
        }
    }

    async function loadJobLogs() {
        try {
            const payload = await common.fetchJson(`/api/backtest/logs/${encodeURIComponent(config.jobId)}?start=${nextLogStart}`);
            const content = document.getElementById('logsContent');
            const scroll = document.getElementById('logsContainer');
            const nearBottom = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 50;
            (payload.logs || []).forEach(line => { content.textContent += `${line}\n`; });
            nextLogStart = payload.next_start || nextLogStart;
            if (nearBottom) scroll.scrollTop = scroll.scrollHeight;
        } catch (_error) {
            // Status polling remains independent from logs.
        }
    }

    async function abortCurrentJob() {
        if (!window.confirm(`Abort job ${config.jobId}?`)) return;
        try {
            await common.fetchJson(`/api/backtest/abort/${encodeURIComponent(config.jobId)}`, { method: 'POST' });
            await loadJobStatus();
        } catch (error) {
            window.alert(`Could not abort job: ${error.message}`);
        }
    }

    async function deleteSelectedJobs() {
        const jobIds = Array.from(selected);
        if (!jobIds.length || !window.confirm(`Delete ${jobIds.length} completed job(s) and associated results?`)) return;
        try {
            const payload = await common.fetchJson('/api/backtest/jobs/delete', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ job_ids: jobIds })
            });
            window.alert(payload.message || 'Jobs deleted.');
            selected.clear();
            await loadJobs();
            await loadQueueStatus();
        } catch (error) {
            window.alert(`Could not delete jobs: ${error.message}`);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.getElementById('jobsSearch').addEventListener('input', common.debounce(() => loadJobs(1), 250));
        document.getElementById('jobsStatusFilter').addEventListener('change', () => loadJobs(1));
        document.getElementById('selectAllJobs').addEventListener('change', event => {
            currentJobs.filter(job => !['batch', 'batch_item'].includes(job.activity_type) && !['queued', 'started'].includes(job.status)).forEach(job => {
                if (event.target.checked) selected.add(String(job.id)); else selected.delete(String(job.id));
            });
            renderJobs();
        });
        document.getElementById('deleteJobsBtn').addEventListener('click', deleteSelectedJobs);
        loadJobs(1);
        loadQueueStatus();
        window.setInterval(() => { if (!document.hidden) loadJobs(); }, 10000);
        window.setInterval(() => { if (!document.hidden) loadQueueStatus(); }, 5000);

        if (config.jobId) {
            loadJobStatus();
            loadJobLogs();
            statusTimer = window.setInterval(() => { if (!document.hidden) loadJobStatus(); }, 3000);
            logsTimer = window.setInterval(() => { if (!document.hidden) {
                updateProgressClocks();
                loadJobLogs();
            } }, 1000);
        }
        window.addEventListener('beforeunload', () => {
            window.clearInterval(statusTimer);
            window.clearInterval(logsTimer);
        });
    });
}());
