(() => {
    'use strict';
    const byId = id => document.getElementById(id);
    const panel = byId('mcpPanel');
    const login = byId('mcpLogin');
    const scopes = [...byId('mcpClient').querySelectorAll('[name=scope]')];
    const date = seconds => seconds ? new Date(seconds * 1000).toLocaleString() : 'Never';
    let token = '';
    let readOnlyLan = false;
    let session = 0;

    function notice(message, error = false) {
        byId('mcpNotice').textContent = message;
        byId('mcpNotice').dataset.error = error;
    }

    function hideSecret() {
        byId('lanToken').value = '';
        byId('lanSecret').hidden = true;
    }

    function lock() {
        hideSecret();
        byId('mcpIssue').reset();
        byId('lanConfig').textContent = '';
        byId('mcpUrl').textContent = '';
        session++;
        token = '';
        panel.hidden = true;
        login.hidden = false;
        ['mcpClients', 'mcpProposals', 'mcpHistory', 'mcpHeartbeat', 'mcpDetails'].forEach(id => byId(id).replaceChildren());
        byId('mcpClient').reset();
        byId('mcpPolicy').reset();
        login.reset();
        notice('');
    }

    async function api(path, method = 'GET', body) {
        const revision = session;
        const response = await fetch('/api/admin/mcp' + path, {
            method, cache: 'no-store', redirect: 'error',
            headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
            body: JSON.stringify(body)
        });
        const data = await response.json();
        if (revision !== session) throw new Error('Console locked.');
        if (response.status === 403) lock();
        if (!response.ok) throw new Error(data.error || 'Request failed. Check activity before retrying.');
        return data;
    }

    function element(tag, text) {
        const node = document.createElement(tag);
        node.textContent = text;
        return node;
    }

    function button(text, fn, danger = false) {
        const node = element('button', text);
        node.type = 'button';
        node.className = danger ? 'btn-danger' : 'btn-secondary';
        node.addEventListener('click', fn);
        return node;
    }

    function showExample() {
        const url = byId('mcpUrl').textContent;
        byId('copyLan').disabled = !url.startsWith('http://');
        if (byId('copyLan').disabled) {
            byId('lanConfig').textContent = '';
            return;
        }
        const headers = readOnlyLan ? undefined : {Authorization: 'Bearer ${STRATSCORER_MCP_TOKEN}'};
        const examples = {
            Codex: readOnlyLan
                ? `[mcp_servers.stratscorer]\nurl = "${url}"\nstartup_timeout_sec = 20.0\ntool_timeout_sec = 120.0`
                : `[mcp_servers.stratscorer]\nurl = "${url}"\nbearer_token_env_var = "STRATSCORER_MCP_TOKEN"`,
            'Claude Code': JSON.stringify({mcpServers: {stratscorer: {type: 'http', url, headers}}}, null, 2),
            Hermes: readOnlyLan ? `mcp_servers:\n  stratscorer:\n    url: "${url}"` : `mcp_servers:\n  stratscorer:\n    url: "${url}"\n    headers:\n      Authorization: "${headers.Authorization}"`,
            OpenClaw: JSON.stringify({mcp: {servers: {stratscorer: {transport: 'streamable-http', url, headers}}}}, null, 2)
        };
        byId('lanConfig').textContent = examples[byId('lanFormat').value];
    }

    byId('lanFormat').addEventListener('change', showExample);
    byId('copyLan').addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(byId('lanConfig').textContent);
            notice('Configuration copied without credentials.');
        } catch {
            notice('Select the configuration and copy manually.', true);
        }
    });
    byId('clearToken').addEventListener('click', hideSecret);
    byId('mcpIssue').addEventListener('submit', async event => {
        event.preventDefault();
        const id = byId('lanName').value;
        if (!confirm('Issue a new token for ' + id + '? Any previous token stops working.')) return;
        hideSecret();
        try {
            const result = await api('/lan-token', 'POST', {id});
            byId('lanToken').value = result.token;
            byId('lanSecret').hidden = false;
            byId('lanToken').select();
            notice('Save this token now. Refresh after saving to see client permissions.');
        } catch (error) {
            notice(error.message, true);
        }
    });

    function render(data) {
        login.hidden = true;
        panel.hidden = false;
        readOnlyLan = data.lan_read_only;
        for (const id of ['mcpIssue', 'mcpClients', 'mcpClient', 'grantHelp', 'lanAuthHelp']) {
            byId(id).hidden = readOnlyLan;
        }
        byId('lanReadHelp').hidden = !readOnlyLan;
        byId('mcpSource').parentElement.hidden = readOnlyLan;
        byId('mcpWrites').parentElement.hidden = readOnlyLan;
        byId('mcpHeartbeat').textContent = data.running ? 'Online · ' + data.active_port : 'No recent heartbeat';
        byId('mcpDetails').textContent = [
            data.enabled ? 'Access enabled' : 'Access disabled',
            !readOnlyLan && data.writes ? 'Proposals enabled' : 'Read only', 'Last heartbeat ' + date(data.heartbeat)
        ].join(' · ');
        byId('mcpEnabled').checked = data.enabled;
        byId('mcpSource').checked = data.source;
        byId('mcpWrites').checked = data.writes;
        byId('mcpPort').parentElement.hidden = data.shared_web;
        byId('mcpPort').value = data.port;
        hideSecret();
        byId('mcpLan').hidden = !data.shared_web && !data.lan_url;
        byId('mcpUrl').textContent = data.lan_url || 'Set MCP_LAN_IP to the server LAN address and restart the web service.';
        showExample();
        const clients = byId('mcpClients');
        clients.replaceChildren();
        for (const client of data.clients) {
            const row = element('article', '');
            row.className = 'mcp-line';
            row.append(element('strong', client.id), element('span', client.scopes.join(', ') || 'Revoked'),
                element('span', client.calls + ' calls · Last ' + date(client.last)),
                button('Edit', () => {
                    byId('mcpId').value = client.id;
                    scopes.forEach(box => box.checked = box.disabled || client.scopes.includes(box.value));
                    byId('mcpId').focus();
                }), button('Revoke', () => {
                    if (confirm('Revoke access for ' + client.id + '?')) saveClient(client.id, []);
                }, true));
            clients.append(row);
        }
        const proposals = byId('mcpProposals');
        proposals.replaceChildren();
        if (!data.proposals.length) proposals.append(element('p', 'No requests yet.'));
        for (const item of data.proposals) {
            const row = element('article', '');
            row.append(element('strong', [item.action, item.client, item.subject, item.state].join(' · ')));
            row.append(element('div', item.id));
            if (item.state === 'pending') {
                row.append(element('pre', JSON.stringify(JSON.parse(item.payload), null, 2)));
                const actions = element('div', '');
                actions.className = 'mcp-line';
                const decide = approve => {
                    if (approve && !confirm('Execute ' + item.action + ' for ' + item.client + ' now?')) return;
                    refresh('/proposals/' + item.id, 'POST', {approve});
                };
                actions.append(button('Approve once', () => decide(true)),
                    button('Reject', () => decide(false), true), element('span', 'Expires ' + date(item.expires)));
                row.append(actions);
            } else if (item.receipt) {
                row.append(element('pre', item.receipt));
            }
            proposals.append(row);
        }
        byId('mcpHistory').replaceChildren(...data.events.map(event => element('div',
            [date(event.at), event.client, event.tool, event.target, event.outcome].join(' · '))));
    }

    async function refresh(path = '', method = 'GET', body) {
        try {
            notice('Loading…');
            if (method !== 'GET') await api(path, method, body);
            render(await api(''));
            notice('Updated ' + new Date().toLocaleTimeString());
            return true;
        } catch (error) {
            notice(error.message, true);
            return false;
        }
    }

    async function saveClient(id, grants) {
        if (await refresh('/clients', 'PUT', {id, scopes: grants})) byId('mcpClient').reset();
    }
    byId('mcpClient').addEventListener('submit', event => {
        event.preventDefault();
        saveClient(byId('mcpId').value.trim(), scopes.filter(box => box.checked).map(box => box.value));
    });
    byId('mcpPolicy').addEventListener('submit', event => {
        event.preventDefault();
        refresh('/policy', 'PUT', {enabled: byId('mcpEnabled').checked, port: Number(byId('mcpPort').value),
            source: byId('mcpSource').checked, writes: byId('mcpWrites').checked});
    });
    login.addEventListener('submit', event => {
        event.preventDefault();
        token = byId('operatorToken').value;
        login.reset();
        refresh();
    });
    byId('mcpRefresh').addEventListener('click', () => refresh());
    byId('mcpLock').addEventListener('click', lock);
    window.addEventListener('pagehide', lock);
})();
