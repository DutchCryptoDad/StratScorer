(() => {
    const form = document.getElementById('discordSettings');
    const status = document.getElementById('discordStatus');
    const feedback = document.getElementById('discordFeedback');
    const webhook = document.getElementById('discordWebhook');
    const enabled = document.getElementById('discordEnabled');
    const test = document.getElementById('discordTest');
    const remove = document.getElementById('discordRemove');
    let saved;
    let busy = false;

    function updateControls() {
        const locked = busy || !saved;
        webhook.disabled = enabled.disabled = form.querySelector('[type=submit]').disabled = locked;
        test.disabled = locked || !saved.enabled || !enabled.checked || webhook.value !== '';
        remove.disabled = busy || (saved && !saved.configured);
    }

    async function request(method, testing = false) {
        if (busy) return;
        busy = true;
        feedback.textContent = testing ? 'Sending test…' : '';
        const options = {method, cache: 'no-store'};
        if (method === 'POST' && !testing) {
            options.headers = {'Content-Type': 'application/json'};
            options.body = JSON.stringify({enabled: enabled.checked, webhook: webhook.value});
            webhook.value = '';
        }
        updateControls();
        try {
            const response = await fetch('/api/admin/discord' + (testing ? '/test' : ''), options);
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Request failed.');
            if (testing) {
                feedback.textContent = data.message;
                return;
            }
            saved = data;
            enabled.checked = saved.enabled;
            webhook.value = '';
            webhook.placeholder = saved.configured ? '••••••••••••••••' : 'https://discord.com/api/webhooks/…';
            status.textContent = saved.configured
                ? (saved.enabled ? 'Enabled' : 'Disabled') + ' · Webhook saved · ' + saved.source
                : 'Disabled · No valid webhook configured';
            if (method === 'POST') feedback.textContent = 'Settings saved.';
            if (method === 'DELETE') feedback.textContent = 'Webhook removed from StratScorer. Delivery disabled.';
        } catch (error) {
            if (!saved) status.textContent = 'Discord settings unavailable';
            feedback.textContent = error.message;
        } finally {
            busy = false;
            updateControls();
        }
    }

    form.addEventListener('input', updateControls);
    form.addEventListener('submit', event => {
        event.preventDefault();
        request('POST');
    });
    test.addEventListener('click', () => request('POST', true));
    remove.addEventListener('click', () => {
        if (confirm('Disable delivery and forget this webhook? This leaves .env and Discord itself unchanged.')) {
            request('DELETE');
        }
    });
    request('GET');
})();
