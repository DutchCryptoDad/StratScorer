(function () {
    'use strict';

    const pending = new Set();

    function updateStar(button, favorite) {
        button.setAttribute('aria-pressed', String(favorite));
        button.textContent = favorite ? '★' : '☆';
    }

    function matchingButtons(key) {
        return Array.from(document.querySelectorAll('.favorite-toggle'))
            .filter(button => button.dataset.favoriteKey === key);
    }

    function button(result, onChange) {
        const strategy = result.strategy_name;
        const timeframe = result.timeframe;
        if (!strategy || !timeframe) return null;
        const key = JSON.stringify([strategy, timeframe]);

        const star = StratScorerDOM.element('button', {className: 'favorite-toggle'});
        star.type = 'button';
        star.dataset.favoriteKey = key;
        star.setAttribute('aria-label', `Favorite ${strategy} · ${timeframe}`);
        star.disabled = pending.has(key);
        updateStar(star, Boolean(result.favorite));

        star.addEventListener('click', async () => {
            if (pending.has(key)) return;
            const favorite = star.getAttribute('aria-pressed') !== 'true';
            const status = document.getElementById('favoritesStatus');
            status.hidden = true;
            pending.add(key);
            matchingButtons(key).forEach(item => { item.disabled = true; });
            try {
                const response = await fetch(`/api/result/${result.id}/favorite`, {
                    method: 'PUT',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({favorite})
                });
                if (!response.ok) {
                    const error = await response.json();
                    throw new Error(error.error || 'Unable to save favorite');
                }
                matchingButtons(key).forEach(item => updateStar(item, favorite));
                onChange();
            } catch (error) {
                status.textContent = error.message;
                status.hidden = false;
            } finally {
                pending.delete(key);
                matchingButtons(key).forEach(item => { item.disabled = false; });
            }
        });
        return star;
    }

    window.StratScorerFavorites = {button};
}());
