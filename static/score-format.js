(function (global) {
    'use strict';

    function escapeHtml(value) {
        return String(value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    function fallbackPresentation(result) {
        const dealBreakers = Array.isArray(result.score_deal_breakers)
            ? result.score_deal_breakers.filter(Boolean).map(String)
            : [];
        const unavailableReasons = Array.isArray(result.score_unavailable_reasons)
            ? result.score_unavailable_reasons.filter(Boolean).map(String)
            : [];
        const score = Number(result.performance_score);
        const grade = result.score_grade;
        const available = result.performance_score !== null
            && result.performance_score !== undefined
            && Number.isFinite(score)
            && grade !== null
            && grade !== undefined
            && String(grade).trim() !== '';
        if (!available) {
            return {
                available: false,
                grade: null,
                value_text: 'N/A',
                display_text: 'N/A',
                reason: unavailableReasons.length
                    ? `Unavailable: ${unavailableReasons.join('; ')}`
                    : 'Unavailable: no usable stored score or grade'
            };
        }
        const valueText = `${score.toFixed(2)}/100`;
        return {
            available: true,
            score,
            grade: String(grade),
            value_text: valueText,
            display_text: `${grade} ${valueText}`,
            reason: dealBreakers.length
                ? `Deal-breaker(s): ${dealBreakers.join('; ')}`
                : (result.score_recommendation || 'Research ranking only')
        };
    }

    function presentation(result) {
        return result && result.score_presentation
            ? result.score_presentation
            : fallbackPresentation(result || {});
    }

    function badgeClass(grade) {
        const first = String(grade || '').charAt(0).toLowerCase();
        return ['a', 'b', 'c', 'd', 'f'].includes(first)
            ? `badge-${first}`
            : 'badge-na';
    }

    function format(result, options) {
        const score = presentation(result);
        const showUnavailableReason = options && options.showUnavailableReason;
        const showValue = options && options.showValue;
        const reason = escapeHtml(score.reason || '');
        if (!score.available) {
            const detail = showUnavailableReason && reason
                ? `<small class="score-unavailable-reason">${reason}</small>`
                : '';
            return `<span class="score-display"><span class="score-badge badge-na" title="${reason}">N/A</span>${detail}</span>`;
        }

        const tooltip = escapeHtml(
            [score.value_text, score.reason].filter(Boolean).join(' — ')
        );
        const value = showValue
            ? ` <span class="score-inline-value">${escapeHtml(score.value_text)}</span>`
            : '';
        return `<span class="score-display" title="${tooltip}">`
            + `<span class="score-badge ${badgeClass(score.grade)}">${escapeHtml(score.grade)}</span> `
            + value
            + `</span>`;
    }

    function createElement(result, options) {
        const score = presentation(result);
        const wrapper = document.createElement('span');
        wrapper.className = 'score-display';
        const badge = document.createElement('span');
        badge.className = `score-badge ${score.available ? badgeClass(score.grade) : 'badge-na'}`;
        badge.textContent = score.available ? String(score.grade) : 'N/A';
        const tooltip = [score.available ? score.value_text : '', score.reason].filter(Boolean).join(' — ');
        badge.title = tooltip;
        wrapper.title = tooltip;
        wrapper.appendChild(badge);
        if (score.available && options && options.showValue) {
            const value = document.createElement('span');
            value.className = 'score-inline-value';
            value.textContent = ` ${score.value_text}`;
            wrapper.appendChild(value);
        }
        if (!score.available && options && options.showUnavailableReason && score.reason) {
            const detail = document.createElement('small');
            detail.className = 'score-unavailable-reason';
            detail.textContent = score.reason;
            wrapper.appendChild(detail);
        }
        return wrapper;
    }

    let activeNote;
    let noteId = 0;

    function unavailableRatio(container, key, message) {
        const button = document.createElement('button');
        const tooltip = document.createElement('span');
        tooltip.id = 'ratio-note-' + (++noteId);
        tooltip.className = 'ratio-tooltip';
        tooltip.setAttribute('role', 'tooltip');
        tooltip.textContent = message;
        tooltip.hidden = true;
        button.type = 'button';
        button.className = 'ratio-info';
        button.textContent = 'ⓘ';
        button.setAttribute('aria-label', 'Why ' + key.replace('_', ' ') + ' is unavailable');
        button.setAttribute('aria-describedby', tooltip.id);
        container.textContent = 'N/A ';
        container.append(button, tooltip);

        function hide() {
            if (activeNote !== hide) return;
            activeNote = null;
            tooltip.hidden = true;
            button.after(tooltip);
            document.removeEventListener('keydown', escape);
            document.removeEventListener('pointerdown', outside);
            document.removeEventListener('scroll', position, true);
            global.removeEventListener('resize', hide);
        }
        function escape(event) {
            if (event.key === 'Escape') hide();
        }
        function outside(event) {
            if (event.target !== button) hide();
        }
        function position() {
            const rect = button.getBoundingClientRect();
            if (!button.isConnected || rect.bottom < 0 || rect.top > global.innerHeight ||
                rect.left > global.innerWidth || rect.right < 0) {
                hide();
                return;
            }
            const width = tooltip.offsetWidth;
            const left = Math.min(rect.left + (rect.width - width) / 2, global.innerWidth - width - 12);
            tooltip.style.left = Math.max(12, left) + 'px';
            const above = rect.top - tooltip.offsetHeight - 8;
            tooltip.style.top = (above >= 8 ? above : rect.bottom + 8) + 'px';
        }
        function show() {
            if (activeNote === hide) return;
            if (activeNote) activeNote();
            activeNote = hide;
            // Keep the explanation clear of scrollable tables and card overflow.
            document.body.appendChild(tooltip);
            tooltip.hidden = false;
            position();
            document.addEventListener('keydown', escape);
            document.addEventListener('pointerdown', outside);
            document.addEventListener('scroll', position, true);
            global.addEventListener('resize', hide);
        }
        button.addEventListener('mouseenter', show);
        button.addEventListener('mouseleave', () => {
            if (document.activeElement !== button) hide();
        });
        button.addEventListener('focus', show);
        button.addEventListener('blur', hide);
        button.addEventListener('click', show);
    }

    function ratioCell(row, result, key, formatter) {
        const message = result.ratio_notes?.[key];
        const value = result[key];
        if (message) {
            unavailableRatio(global.StratScorerDOM.cell(row, ''), key, message);
            return;
        }
        const cell = global.StratScorerDOM.cell(row, formatter(value), value > 1 ? 'positive' : 'negative');
        if (Number.isFinite(value)) cell.dataset.value = value;
    }

    global.StratScorerScore = { unavailableRatio, ratioCell, presentation, badgeClass, format, createElement, escapeHtml };
})(window);
