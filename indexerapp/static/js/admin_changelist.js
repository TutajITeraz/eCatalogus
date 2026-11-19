// Admin change lists (css/admin_changelist.css):
//  - "Kolumny" menu to show / hide result columns,
//  - drag the right edge of a column header to resize it.
// Choices are kept per list (URL path) in localStorage; the page works the
// same without it.
(function () {
    'use strict';

    const STORAGE_PREFIX = 'lpAdminCols:v1:';
    const MIN_WIDTH = 40;
    const DEFAULT_WIDTH = 150;

    function storageKey() {
        return STORAGE_PREFIX + window.location.pathname;
    }

    function loadState() {
        try {
            const raw = window.localStorage.getItem(storageKey());
            const parsed = raw ? JSON.parse(raw) : null;
            if (parsed && typeof parsed === 'object') {
                return {
                    hidden: Array.isArray(parsed.hidden) ? parsed.hidden : [],
                    widths: parsed.widths && typeof parsed.widths === 'object' ? parsed.widths : {},
                };
            }
        } catch (e) { /* ignore */ }
        return { hidden: [], widths: {} };
    }

    function saveState(state) {
        try {
            const empty = !state.hidden.length && !Object.keys(state.widths).length;
            if (empty) window.localStorage.removeItem(storageKey());
            else window.localStorage.setItem(storageKey(), JSON.stringify(state));
        } catch (e) { /* ignore */ }
    }

    function init() {
        const table = document.getElementById('result_list');
        if (!table || !table.tHead) return;
        const headRow = table.tHead.rows[0];
        if (!headRow) return;
        const results = table.closest('.results') || table.parentElement;

        // One entry per header cell; the action checkbox column is not managed.
        const columns = Array.from(headRow.cells).map((th, index) => {
            const match = /(?:^|\s)column-(\S+)/.exec(th.className);
            return {
                th,
                index,
                key: match ? match[1] : 'idx-' + index,
                label: (th.querySelector('.text') || th).textContent.trim() || '#' + (index + 1),
                managed: !th.classList.contains('action-checkbox-column'),
            };
        });
        const managed = columns.filter((c) => c.managed);
        if (!managed.length) return;

        const state = loadState();
        const knownKeys = new Set(managed.map((c) => c.key));
        state.hidden = state.hidden.filter((k) => knownKeys.has(k));
        if (state.hidden.length >= managed.length) state.hidden = [];

        // Hiding is done with nth-child rules, so it covers every row at once.
        const styleEl = document.createElement('style');
        document.head.appendChild(styleEl);

        function isHidden(col) {
            return state.hidden.includes(col.key);
        }

        function applyVisibility() {
            styleEl.textContent = columns
                .filter((c) => c.managed && isHidden(c))
                .map((c) => `#result_list tr > :nth-child(${c.index + 1}) { display: none; }`)
                .join('\n');
        }

        function hasWidths() {
            return Object.keys(state.widths).length > 0;
        }

        function applyWidths() {
            if (!hasWidths()) {
                table.classList.remove('lp-fixed');
                table.style.width = '';
                columns.forEach((c) => { c.th.style.width = ''; });
                return;
            }
            // Freeze every visible column: measured width (auto layout) unless set.
            if (!table.classList.contains('lp-fixed')) {
                columns.forEach((c) => {
                    if (!c.managed || isHidden(c) || state.widths[c.key]) return;
                    c.measured = Math.round(c.th.getBoundingClientRect().width);
                });
            }
            let total = 0;
            columns.forEach((c) => {
                if (c.managed && isHidden(c)) return;
                const w = c.managed
                    ? (state.widths[c.key] || c.measured || DEFAULT_WIDTH)
                    : Math.max(Math.round(c.th.getBoundingClientRect().width), 30);
                c.th.style.width = w + 'px';
                total += w;
            });
            table.style.width = total + 'px';
            table.classList.add('lp-fixed');
        }

        // ---- "Kolumny" menu ----
        const tools = document.createElement('div');
        tools.className = 'lp-col-tools';

        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'button lp-col-btn';
        button.setAttribute('aria-haspopup', 'true');
        button.setAttribute('aria-expanded', 'false');

        const hint = document.createElement('span');
        hint.className = 'lp-col-hint';
        hint.textContent = 'Szerokość kolumny: przeciągnij prawą krawędź nagłówka.';

        const menu = document.createElement('div');
        menu.className = 'lp-col-menu';
        menu.hidden = true;

        const actions = document.createElement('div');
        actions.className = 'lp-col-menu-actions';
        function actionLink(text, handler) {
            const a = document.createElement('a');
            a.href = '#';
            a.textContent = text;
            a.addEventListener('click', (e) => { e.preventDefault(); handler(); });
            actions.appendChild(a);
        }
        menu.appendChild(actions);

        const checkboxes = managed.map((col) => {
            const label = document.createElement('label');
            const cb = document.createElement('input');
            cb.type = 'checkbox';
            cb.checked = !isHidden(col);
            cb.addEventListener('change', () => {
                if (!cb.checked) {
                    if (managed.filter((c) => !isHidden(c)).length <= 1) {
                        cb.checked = true; // keep at least one column
                        return;
                    }
                    state.hidden.push(col.key);
                } else {
                    state.hidden = state.hidden.filter((k) => k !== col.key);
                }
                refresh();
            });
            label.appendChild(cb);
            label.appendChild(document.createTextNode(col.label));
            menu.appendChild(label);
            return { col, cb };
        });

        actionLink('Pokaż wszystkie', () => {
            state.hidden = [];
            refresh();
        });
        actionLink('Resetuj szerokości', () => {
            state.widths = {};
            columns.forEach((c) => { delete c.measured; });
            refresh();
        });

        function updateButton() {
            const n = state.hidden.length;
            button.textContent = n ? `Kolumny (${n} ukrytych) ▾` : 'Kolumny ▾';
        }

        function refresh() {
            checkboxes.forEach(({ col, cb }) => { cb.checked = !isHidden(col); });
            applyVisibility();
            applyWidths();
            updateButton();
            saveState(state);
        }

        function setMenuOpen(open) {
            menu.hidden = !open;
            button.setAttribute('aria-expanded', String(open));
        }
        button.addEventListener('click', () => setMenuOpen(menu.hidden));
        document.addEventListener('click', (e) => {
            if (!menu.hidden && !tools.contains(e.target)) setMenuOpen(false);
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && !menu.hidden) setMenuOpen(false);
        });

        tools.appendChild(button);
        tools.appendChild(hint);
        tools.appendChild(menu);
        results.parentNode.insertBefore(tools, results);

        // ---- resizing ----
        managed.forEach((col) => {
            const handle = document.createElement('span');
            handle.className = 'lp-col-resizer';
            handle.title = 'Przeciągnij, by zmienić szerokość (dwuklik: domyślna)';
            col.th.appendChild(handle);

            handle.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); });
            handle.addEventListener('dblclick', (e) => {
                e.preventDefault();
                e.stopPropagation();
                // Back to auto layout so applyWidths() re-measures the
                // columns without a set width, this one included.
                delete state.widths[col.key];
                columns.forEach((c) => { delete c.measured; c.th.style.width = ''; });
                table.classList.remove('lp-fixed');
                table.style.width = '';
                refresh();
            });

            handle.addEventListener('mousedown', (e) => {
                if (e.button !== 0) return;
                e.preventDefault();
                e.stopPropagation();
                if (!table.classList.contains('lp-fixed')) {
                    state.widths[col.key] = Math.round(col.th.getBoundingClientRect().width);
                    applyWidths();
                }
                const startX = e.clientX;
                const startWidth = col.th.getBoundingClientRect().width;
                const startTotal = table.getBoundingClientRect().width;
                handle.classList.add('is-dragging');
                document.body.classList.add('lp-col-resizing');

                function onMove(ev) {
                    const w = Math.max(MIN_WIDTH, Math.round(startWidth + ev.clientX - startX));
                    col.th.style.width = w + 'px';
                    table.style.width = Math.round(startTotal - startWidth + w) + 'px';
                    state.widths[col.key] = w;
                }
                function onUp() {
                    document.removeEventListener('mousemove', onMove);
                    document.removeEventListener('mouseup', onUp);
                    handle.classList.remove('is-dragging');
                    document.body.classList.remove('lp-col-resizing');
                    saveState(state);
                }
                document.addEventListener('mousemove', onMove);
                document.addEventListener('mouseup', onUp);
            });
        });

        applyVisibility();
        applyWidths();
        updateButton();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
