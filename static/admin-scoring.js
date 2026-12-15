(() => {
    const endpoint = '/api/admin/scoring-weights';
    const form = document.getElementById('scoring-weights-form');
    const fields = document.getElementById('scoring-weights-fields');
    const inputs = document.getElementById('scoring-weights-inputs');
    const status = document.getElementById('scoring-weights-status');
    const total = document.getElementById('scoring-weights-total');
    const submit = form.querySelector('button[type="submit"]');
    let profile;

    function updateTotal() {
        const numbers = [...inputs.querySelectorAll('input')].map(input => input.valueAsNumber);
        const sum = numbers.reduce((current, value) => current + value, 0);
        const valid = numbers.every(value => Number.isFinite(value) && value >= 0 && value <= 100)
            && Math.abs(sum - 100) <= 0.000001;
        total.textContent = Number.isFinite(sum)
            ? `Total weight: ${Number(sum.toFixed(8))}%`
            : 'Enter a weight for every indicator.';
        submit.disabled = !valid;
    }

    async function requestProfile(options) {
        const response = await fetch(endpoint, options);
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error || 'Unable to update scoring weights.');
        return payload;
    }

    async function load() {
        try {
            profile = await requestProfile();
            for (const {key, label} of profile.indicators) {
                const input = document.createElement('input');
                Object.assign(input, {
                    className: 'form-control', id: `scoring-weight-${key}`, name: key,
                    type: 'number', min: '0', max: '100', step: 'any', required: true,
                    value: profile.weights[key],
                });
                const field = document.createElement('div');
                const caption = document.createElement('label');
                caption.htmlFor = input.id;
                caption.textContent = label;
                field.append(caption, input);
                inputs.append(field);
            }
            status.textContent = '';
            fields.disabled = false;
            updateTotal();
        } catch (error) {
            status.textContent = error.message;
        }
    }

    form.addEventListener('input', updateTotal);
    document.getElementById('scoring-weights-reset').addEventListener('click', () => {
        for (const input of inputs.querySelectorAll('input')) {
            input.value = profile.defaults[input.name];
        }
        updateTotal();
        status.textContent = 'Default weights loaded into the form. Recalculate to apply them.';
    });

    form.addEventListener('submit', async event => {
        event.preventDefault();
        const weights = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, Number(value)]));
        fields.disabled = true;
        status.textContent = 'Recalculating scores from saved results…';
        try {
            const result = await requestProfile({
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({weights, config_hash: profile.config_hash}),
            });
            profile.config_hash = result.config_hash;
            status.textContent = `Processed ${result.total_backtests} saved results (${result.complete} scored, ${result.unavailable} unavailable). ${result.scores_changed} score values changed. Best timeframe changed for ${result.league_timeframes_changed} strategies.`;
        } catch (error) {
            status.textContent = error.message;
        } finally {
            fields.disabled = false;
        }
    });

    load();
})();
