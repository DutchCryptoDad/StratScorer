(function () {
    'use strict';

    const storageKey = 'stratscorer.compare-results';
    const limit = 4;
    const picker = document.getElementById('comparisonPicker');
    const count = document.getElementById('comparisonCount');
    const open = document.getElementById('openComparison');
    const clear = document.getElementById('clearComparison');
    const list = document.getElementById('comparisonSelection');
    let selected = new Map();

    function restore() {
        try {
            const saved = JSON.parse(sessionStorage.getItem(storageKey) || '[]');
            selected = new Map(saved.filter(item => Number.isSafeInteger(item.id) &&
                item.id > 0 && typeof item.label === 'string').slice(0, limit).map(item => [item.id, item.label]));
        } catch (_error) {
            // The picker remains usable when session storage is disabled.
        }
    }

    function save() {
        try {
            const items = Array.from(selected, ([id, label]) => ({id, label}));
            sessionStorage.setItem(storageKey, JSON.stringify(items));
        } catch (_error) {
            // Keep the current selection in memory.
        }
    }

    function updateControl(input) {
        input.checked = selected.has(Number(input.value));
        input.disabled = !input.checked && selected.size >= limit;
    }

    function render() {
        count.textContent = `${selected.size} of ${limit} selected`;
        open.disabled = selected.size < 2;
        clear.disabled = selected.size === 0;
        document.querySelectorAll('.comparison-checkbox').forEach(updateControl);
        list.replaceChildren();
        for (const [id, label] of selected) {
            const item = StratScorerDOM.element('li');
            const remove = StratScorerDOM.element('button', {text: '×', className: 'comparison-remove'});
            remove.type = 'button';
            remove.setAttribute('aria-label', `Remove ${label} from comparison`);
            remove.addEventListener('click', () => change(id, label, false));
            item.append(document.createTextNode(label), remove);
            list.appendChild(item);
        }
        list.hidden = selected.size === 0;
    }

    function change(id, label, checked) {
        if (!checked) selected.delete(id);
        else if (selected.size < limit) selected.set(id, label);
        save();
        render();
    }

    function checkbox(result) {
        const input = StratScorerDOM.element('input', {className: 'comparison-checkbox'});
        const id = Number(result.id);
        const label = `${result.strategy_name || 'Strategy'} · ${result.timeframe || 'Unknown timeframe'} · #${id}`;
        input.type = 'checkbox';
        input.value = String(id);
        input.setAttribute('aria-label', `Compare ${label}`);
        updateControl(input);
        input.addEventListener('change', () => change(id, label, input.checked));
        return input;
    }

    if (picker) {
        restore();
        render();
        window.addEventListener('pageshow', event => {
            if (event.persisted) {
                restore();
                render();
            }
        });
        clear.addEventListener('click', () => {
            selected.clear();
            save();
            render();
        });
        open.addEventListener('click', () => {
            if (selected.size < 2) return;
            const params = new URLSearchParams();
            for (const id of selected.keys()) params.append('id', String(id));
            window.open(`/results/compare?${params}`, '_blank', 'noopener');
        });
    }

    window.StratScorerComparison = {checkbox};
}());
