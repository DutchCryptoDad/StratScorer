(function () {
    'use strict';

    function debounce(callback, wait) {
        let timeout;
        return (...args) => {
            window.clearTimeout(timeout);
            timeout = window.setTimeout(() => callback(...args), wait);
        };
    }

    async function fetchJson(url, options) {
        const response = await fetch(url, options);
        let payload = {};
        try {
            payload = await response.json();
        } catch (_error) {
            payload = {};
        }
        if (!response.ok) {
            const error = new Error(payload.error || `Request failed (${response.status})`);
            error.status = response.status;
            error.payload = payload;
            throw error;
        }
        return payload;
    }

    function formatDate(value) {
        if (!value) return '-';
        const date = new Date(value);
        return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
    }

    function statusClass(status) {
        return {
            enqueue_unknown: 'status-warning', queued: 'status-queued', started: 'status-running', completed: 'status-completed',
            succeeded: 'status-success', failed: 'status-failed', aborted: 'status-failed',
            canceled: 'status-failed', cut_off: 'status-cut-off',
            completed_with_errors: 'status-warning', in_progress: 'status-warning',
            not_tested: 'status-muted'
        }[status] || 'status-unknown';
    }

    function badge(status, label) {
        return StratScorerDOM.element('span', {
            text: label || (status === 'enqueue_unknown' ? 'Queue unconfirmed' : String(status || 'unknown').replace('_', ' ')),
            className: `status-badge ${statusClass(status)}`
        });
    }

    function button(label, className, handler) {
        const element = StratScorerDOM.element('button', { text: label, className });
        element.type = 'button';
        element.addEventListener('click', handler);
        return element;
    }

    function renderPagination(container, pagination, onPage) {
        StratScorerDOM.clear(container);
        if (!pagination || pagination.total_pages <= 1) return;
        const previous = button('Previous', 'btn-secondary', () => onPage(pagination.page - 1));
        previous.disabled = pagination.page <= 1;
        const next = button('Next', 'btn-secondary', () => onPage(pagination.page + 1));
        next.disabled = pagination.page >= pagination.total_pages;
        container.append(
            previous,
            StratScorerDOM.element('span', {
                text: `Page ${pagination.page} of ${pagination.total_pages} · ${pagination.total} results`,
                className: 'pagination-info'
            }),
            next
        );
    }

    function appendDetail(container, label, value) {
        const row = StratScorerDOM.element('p');
        row.append(
            StratScorerDOM.element('strong', { text: `${label}: ` }),
            document.createTextNode(value == null || value === '' ? '-' : String(value))
        );
        container.appendChild(row);
    }

    window.StratScorerBacktests = {
        appendDetail,
        badge,
        button,
        debounce,
        fetchJson,
        formatDate,
        renderPagination,
        statusClass
    };
}());
