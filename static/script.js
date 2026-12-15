const THEME_KEY = 'theme-preference';

function resolveTheme(mode) {
    const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    if (mode === 'system') {
        return prefersDark ? 'dark' : 'light';
    }
    return mode;
}

function applyTheme(mode) {
    const resolved = resolveTheme(mode);
    document.documentElement.dataset.theme = resolved;
    document.documentElement.dataset.themeMode = mode;
    const select = document.getElementById('themeSelect');
    if (select && select.value !== mode) {
        select.value = mode;
    }
}

function saveAndApplyTheme(mode) {
    localStorage.setItem(THEME_KEY, mode);
    applyTheme(mode);
}

function setupThemeToggle() {
    const select = document.getElementById('themeSelect');
    const stored = localStorage.getItem(THEME_KEY) || 'system';
    applyTheme(stored);

    if (select) {
        select.value = stored;
        select.addEventListener('change', (event) => {
            saveAndApplyTheme(event.target.value);
        });
    }

    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
    const syncSystemTheme = () => {
        const currentMode = localStorage.getItem(THEME_KEY) || 'system';
        if (currentMode === 'system') {
            applyTheme('system');
        }
    };

    if (mediaQuery.addEventListener) {
        mediaQuery.addEventListener('change', syncSystemTheme);
    } else if (mediaQuery.addListener) {
        mediaQuery.addListener(syncSystemTheme);
    }
}

function renderServiceHealth(payload) {
    const container = document.getElementById('serviceHealth');
    if (!container) return;
    container.replaceChildren();

    const summary = document.createElement('span');
    summary.className = 'service-health-summary';
    summary.textContent = 'Services';
    container.appendChild(summary);

    for (const service of payload.services || []) {
        const item = document.createElement('span');
        const status = ['green', 'orange', 'red'].includes(service.status) ? service.status : 'orange';
        item.className = `service-health-item service-health-${status}`;
        item.tabIndex = 0;
        item.dataset.reason = service.reason || ({green: 'Healthy', orange: 'Needs attention', red: 'Unavailable'})[status];
        item.title = `${service.name}: ${item.dataset.reason}`;
        item.setAttribute('aria-label', item.title);

        const dot = document.createElement('span');
        dot.className = 'service-health-dot';
        dot.setAttribute('aria-hidden', 'true');
        const name = document.createElement('span');
        name.textContent = service.name;
        item.append(dot, name);
        container.appendChild(item);
    }
}

function renderServiceHealthUnavailable(reason) {
    renderServiceHealth({services: [{
        name: 'Status API',
        status: 'red',
        reason
    }]});
}

async function refreshServiceHealth() {
    try {
        const response = await fetch('/api/service-health', {cache: 'no-store'});
        if (response.status === 403) {
            renderServiceHealthUnavailable('Status access denied. Use the local address or an SSH tunnel.');
            return;
        }
        if (!response.ok) {
            renderServiceHealthUnavailable(`Service status request failed (HTTP ${response.status}).`);
            return;
        }
        renderServiceHealth(await response.json());
    } catch (_error) {
        renderServiceHealthUnavailable('No usable response from /api/service-health. Check the connection.');
    }
}

function setupServiceHealth() {
    if (!document.getElementById('serviceHealth')) return;
    refreshServiceHealth();
    window.setInterval(refreshServiceHealth, 15000);
}

document.addEventListener('DOMContentLoaded', () => {
    setupThemeToggle();
    setupServiceHealth();
});

console.log('StratScorer2026 Web Interface Loaded');
