(function (global) {
    'use strict';

    function clear(node) {
        node.replaceChildren();
        return node;
    }

    function element(tagName, options = {}) {
        const node = document.createElement(tagName);
        if (options.className) node.className = options.className;
        if (options.text !== undefined) node.textContent = String(options.text ?? '');
        if (options.title !== undefined) node.title = String(options.title ?? '');
        return node;
    }

    function cell(row, value, className = '') {
        const node = element('td', { text: value, className });
        row.appendChild(node);
        return node;
    }

    function emptyTable(tbody, message, columns, className = '') {
        clear(tbody);
        const row = element('tr');
        const node = cell(row, message, className);
        node.colSpan = columns;
        tbody.appendChild(row);
    }

    function resultLink(resultId, label = 'View') {
        const id = Number(resultId);
        if (!Number.isSafeInteger(id) || id < 1) {
            return element('span', { text: 'Unavailable' });
        }
        const link = element('a', { text: label, className: 'btn-detail' });
        link.href = `/report/${id}`;
        link.style.textDecoration = 'none';
        link.style.display = 'inline-block';
        return link;
    }

    global.StratScorerDOM = { clear, element, cell, emptyTable, resultLink };
})(window);
