// Data consistency (/static/page.html?p=data_consistency).
// Backend: DataConsistencyView (/data-consistency/), logic in indexerapp/data_consistency.py.
// "Find duplicates" only reads; "Repair" sends exactly the groups, variants and records
// that are ticked on the page.

(function () {
    const API = () => `${pageRoot}/data-consistency/`;

    const st = {
        meta: null,      // GET response: models, presets, main_writes_allowed, can_apply
        result: null,    // last check response
        request: null,   // parameters of the last check
        groups: [],      // per group UI state
    };

    const $ = (id) => document.getElementById(id);
    const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));

    // Make spaces that matter visible: leading/trailing/double spaces and line breaks.
    function showValue(value) {
        const text = String(value);
        let html = esc(text)
            .replace(/\n/g, '<span class="dc-ws" title="line break">↵</span>\n')
            .replace(/ {2,}/g, (m) => `<span class="dc-ws" title="${m.length} spaces">${'⎵'.repeat(m.length)}</span>`)
            .replace(/^ /, '<span class="dc-ws" title="leading space">⎵</span>')
            .replace(/ $/, '<span class="dc-ws" title="trailing space">⎵</span>');
        return `<span class="dc-value">${html}</span>`;
    }

    async function api(method, body) {
        const resp = await fetch(API(), {
            method,
            credentials: 'include',
            headers: body ? { 'Content-Type': 'application/json', 'X-CSRFToken': getCookie('csrftoken') } : {},
            body: body ? JSON.stringify(body) : undefined,
        });
        let data = null;
        try { data = await resp.json(); } catch (e) { /* non-JSON error page */ }
        if (!resp.ok) {
            const err = new Error((data && (data.error || data.detail)) || `HTTP ${resp.status}`);
            err.status = resp.status;
            throw err;
        }
        return data;
    }

    // ------------------------------------------------------------------ step 1
    function modelInfo(name) {
        return (st.meta.models || []).find((m) => m.model === name);
    }

    function renderModels() {
        $('dc-preset').innerHTML = '<option value="">-</option>' + st.meta.presets.map((p, i) =>
            `<option value="${i}">${esc(p.label)}</option>`).join('');
        $('dc-model').innerHTML = st.meta.models.map((m) =>
            `<option value="${esc(m.model)}">${esc(m.model)} (${esc(m.table)})</option>`).join('');
    }

    function renderFields(selected) {
        const info = modelInfo($('dc-model').value);
        if (!info) return;
        const chosen = new Set(selected || []);
        $('dc-fields').innerHTML = info.fields.map((f) => `
            <label class="imp-check"><input type="checkbox" value="${esc(f.name)}" ${chosen.has(f.name) ? 'checked' : ''}>
            <span>${esc(f.name)}</span></label>`).join('');
        const notes = [`category: ${info.category}`, `${info.references} reference(s) from other tables`];
        if (!info.can_merge_records) notes.push('no uuid: records cannot be merged');
        $('dc-model-info').textContent = notes.join(' · ');
        const recordsRadio = document.querySelector('input[name=dc-mode][value=records]');
        recordsRadio.disabled = !info.can_merge_records;
        if (!info.can_merge_records) document.querySelector('input[name=dc-mode][value=values]').checked = true;
    }

    function applyPreset() {
        const preset = st.meta.presets[$('dc-preset').value];
        if (!preset) return;
        $('dc-model').value = preset.model;
        renderFields(preset.fields);
        const radio = document.querySelector(`input[name=dc-mode][value=${preset.mode}]`);
        if (radio && !radio.disabled) radio.checked = true;
    }

    function currentRequest() {
        return {
            model: $('dc-model').value,
            fields: Array.from($('dc-fields').querySelectorAll('input:checked')).map((i) => i.value),
            mode: document.querySelector('input[name=dc-mode]:checked').value,
            max_distance: parseInt($('dc-distance').value, 10) || 0,
            min_length: parseInt($('dc-minlen').value, 10) || 1,
            ignore_case: $('dc-case').checked,
            ignore_accents: $('dc-accents').checked,
            ignore_punctuation: $('dc-punct').checked,
        };
    }

    async function runCheck() {
        const request = currentRequest();
        if (!request.fields.length) { $('dc-check-status').textContent = 'Choose at least one column.'; return; }
        if (request.mode === 'values' && request.fields.length > 1) {
            $('dc-check-status').textContent = 'Rewriting values works on one column: choose one column, or merge records.';
            return;
        }
        $('dc-check').disabled = true;
        $('dc-check-status').innerHTML = '<span class="imp-spinner">Comparing…</span>';
        try {
            st.result = await api('POST', { action: 'check', ...request });
            st.request = request;
            initGroupState();
            renderResults();
            $('dc-check-status').textContent = '';
        } catch (e) {
            $('dc-check-status').textContent = e.message;
        } finally {
            $('dc-check').disabled = false;
        }
    }

    // ------------------------------------------------------------------ step 2
    function initGroupState() {
        const records = st.request.mode === 'records';
        st.groups = st.result.groups.map((g) => {
            const state = { selected: true, variants: g.variants.map(() => true) };
            if (records) {
                // keep the record with the most references, the most frequent spelling first
                let best = null;
                g.variants.forEach((v) => (v.records || []).forEach((r) => {
                    if (!best || r.references > best.references) best = r;
                }));
                state.keep = best ? best.pk : null;
                state.records = {};
                g.variants.forEach((v) => (v.records || []).forEach((r) => { state.records[r.pk] = true; }));
            } else {
                state.keepIndex = 0;
                state.keepText = g.variants[0].value.trim().replace(/\s+/g, ' ');
            }
            return state;
        });
    }

    function renderResults() {
        const r = st.result;
        $('dc-results-card').classList.remove('is-disabled');
        $('dc-apply-card').classList.toggle('is-disabled', !r.groups.length);
        $('dc-summary').innerHTML = `<b>${r.group_count}</b> group(s) in ${r.distinct_values} different values of
            <code>${esc(r.table)}.${esc(r.fields.join(' + '))}</code>` +
            (r.truncated ? ` - the first ${r.groups.length} are shown; repair them and check again for the rest.` : '.');

        const warnings = [];
        if (r.category === 'main' && !st.meta.main_writes_allowed) {
            warnings.push(`<div class="imp-note warn"><b>${esc(r.model)}</b> is a shared vocabulary (category “main”)
                curated in eCatalogus: it can be checked here but repaired only there (or with
                <code>ETL_ALLOW_MAIN_EDITS</code> for rows that exist only on this instance).</div>`);
        }
        if (!st.meta.can_apply) {
            warnings.push('<div class="imp-note info">You can check, but only a superuser can repair.</div>');
        }
        if (r.mode === 'records') {
            warnings.push(`<div class="imp-note info">Merging records: pick the record to <b>keep</b> (●) in each group.
                The ticked records are merged into it: their references are moved, then they are deleted.
                Untick a record or a whole spelling to leave it alone.</div>`);
        } else {
            warnings.push(`<div class="imp-note info">Rewriting values: every ticked spelling becomes the text in
                “Keep as” (you may correct it, e.g. add a missing letter). Untick spellings that are a different name.</div>`);
        }
        $('dc-warnings').innerHTML = warnings.join('');
        $('dc-toolbar').classList.toggle('imp-hidden', !r.groups.length);
        renderGroups();
    }

    function groupHtml(g, gi) {
        const s = st.groups[gi];
        const records = st.request.mode === 'records';
        const rows = g.variants.map((v, vi) => {
            let control;
            if (records) {
                control = (v.records || []).map((rec) => `
                    <label title="uuid ${esc(rec.uuid || '-')}">
                        <input type="radio" name="dc-keep-${gi}" data-g="${gi}" data-keep-pk="${rec.pk}" ${s.keep === rec.pk ? 'checked' : ''}>
                        <input type="checkbox" data-g="${gi}" data-rec="${rec.pk}" ${s.records[rec.pk] ? 'checked' : ''}>
                        #${rec.pk} · ${rec.references} ref.</label>`).join('');
                control = `<div class="dc-records">${control}</div>`;
            } else {
                control = `<label class="imp-check" style="white-space:nowrap"><input type="radio" name="dc-keep-${gi}" data-g="${gi}" data-keep-index="${vi}" ${s.keepIndex === vi ? 'checked' : ''}> <span>keep this</span></label>`;
            }
            return `<tr>
                <td style="width:28px"><input type="checkbox" data-g="${gi}" data-v="${vi}" ${s.variants[vi] ? 'checked' : ''}></td>
                <td>${showValue(v.value)}</td>
                <td class="num">${v.rows}</td>
                <td class="num">${v.distance ? '±' + v.distance : ''}</td>
                <td>${control}</td>
            </tr>`;
        }).join('');
        const keepAs = records ? '' : `
            <label class="imp-muted">Keep as <input type="text" data-g="${gi}" data-keep-text value="${esc(s.keepText)}" style="min-width:320px"></label>`;
        return `<div class="dc-group ${s.selected ? '' : 'is-off'}" data-group="${gi}">
            <div class="dc-group-head">
                <label class="imp-check"><input type="checkbox" data-g="${gi}" data-select ${s.selected ? 'checked' : ''}> <span><b>Repair this group</b></span></label>
                <span class="imp-badge">${esc(g.kind)}</span>
                <span class="dc-grow"></span>
                ${keepAs}
            </div>
            <table class="imp-table"><thead><tr><th></th><th>Spelling</th><th class="num">Rows</th><th class="num">Diff.</th><th>${records ? 'Records (● keep, ☑ merge)' : ''}</th></tr></thead>
            <tbody>${rows}</tbody></table>
        </div>`;
    }

    function renderGroups() {
        const q = $('dc-filter').value.trim().toLowerCase();
        $('dc-groups').innerHTML = st.result.groups.map((g, gi) => {
            if (q && !g.variants.some((v) => v.value.toLowerCase().includes(q))) return '';
            return groupHtml(g, gi);
        }).join('') || '<p class="imp-muted">No groups: no value is written in two ways with these settings.</p>';
        updateCount();
    }

    function updateCount() {
        const n = st.groups.filter((s) => s.selected).length;
        $('dc-selected-count').textContent = `${n} of ${st.groups.length} selected`;
        $('dc-apply').disabled = !n || !st.meta.can_apply ||
            (st.result.category === 'main' && !st.meta.main_writes_allowed);
    }

    function onGroupsInput(e) {
        const t = e.target;
        const gi = parseInt(t.dataset.g, 10);
        if (Number.isNaN(gi)) return;
        const s = st.groups[gi];
        const g = st.result.groups[gi];
        if (t.hasAttribute('data-select')) {
            s.selected = t.checked;
            t.closest('.dc-group').classList.toggle('is-off', !s.selected);
        } else if (t.dataset.v !== undefined) {
            const vi = parseInt(t.dataset.v, 10);
            s.variants[vi] = t.checked;
            if (st.request.mode === 'records') {
                (g.variants[vi].records || []).forEach((r) => { s.records[r.pk] = t.checked; });
                renderGroups();
            }
        } else if (t.dataset.keepIndex !== undefined) {
            s.keepIndex = parseInt(t.dataset.keepIndex, 10);
            s.keepText = g.variants[s.keepIndex].value.trim().replace(/\s+/g, ' ');
            s.variants[s.keepIndex] = true;
            renderGroups();
        } else if (t.dataset.keepPk !== undefined) {
            s.keep = parseInt(t.dataset.keepPk, 10);
            s.records[s.keep] = true;
            renderGroups();
        } else if (t.dataset.rec !== undefined) {
            s.records[parseInt(t.dataset.rec, 10)] = t.checked;
        } else if (t.hasAttribute('data-keep-text')) {
            s.keepText = t.value;
        }
        updateCount();
    }

    // ------------------------------------------------------------------ step 3
    function buildPlan() {
        const records = st.request.mode === 'records';
        const groups = [];
        st.result.groups.forEach((g, gi) => {
            const s = st.groups[gi];
            if (!s.selected) return;
            if (records) {
                const merge = [];
                g.variants.forEach((v, vi) => (v.records || []).forEach((r) => {
                    if (s.variants[vi] && s.records[r.pk] && r.pk !== s.keep) merge.push(r.pk);
                }));
                if (s.keep != null && merge.length) groups.push({ keep: s.keep, merge });
            } else {
                const keep = (s.keepText || '').trim();
                const variants = g.variants.filter((v, vi) => s.variants[vi]).map((v) => v.value);
                if (keep && variants.some((v) => v !== keep)) groups.push({ keep, variants });
            }
        });
        return { action: 'apply', model: st.request.model, fields: st.request.fields, mode: st.request.mode, groups };
    }

    function downloadPlan() {
        const plan = buildPlan();
        plan.check = st.request;
        const blob = new Blob([JSON.stringify(plan, null, 2)], { type: 'application/json' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `data-consistency-${st.request.model}-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.json`;
        a.click();
        URL.revokeObjectURL(a.href);
    }

    async function apply() {
        const plan = buildPlan();
        if (!plan.groups.length) { $('dc-apply-result').innerHTML = '<div class="imp-note warn">Nothing to change in the selected groups.</div>'; return; }
        const what = plan.mode === 'records'
            ? `merge ${plan.groups.reduce((n, g) => n + g.merge.length, 0)} record(s) into ${plan.groups.length} kept record(s) and delete them`
            : `rewrite the values of ${plan.groups.length} group(s)`;
        if (!confirm(`This will ${what} in ${plan.model}. Continue?`)) return;
        $('dc-apply').disabled = true;
        $('dc-apply-result').innerHTML = '<p class="imp-muted imp-spinner">Repairing…</p>';
        try {
            const res = await api('POST', { ...plan, confirm: true });
            const s = res.summary;
            const moved = Object.entries(s.moved || {}).map(([k, v]) => `<li><code>${esc(k)}</code>: ${v}</li>`).join('');
            const dropped = Object.entries(s.dropped_duplicate_links || {}).map(([k, v]) => `<li><code>${esc(k)}</code>: ${v}</li>`).join('');
            $('dc-apply-result').innerHTML = `<div class="imp-note ok">Done: ${s.groups} group(s).
                ${s.mode === 'values' ? `${s.rows_changed} row(s) rewritten.` : `${s.records_deleted} record(s) merged and deleted.`}
                ${moved ? `<br>References moved:<ul>${moved}</ul>` : ''}
                ${dropped ? `<br>Links that already existed on the kept record (removed):<ul>${dropped}</ul>` : ''}
                </div>`;
            await runCheck();
        } catch (e) {
            $('dc-apply-result').innerHTML = `<div class="imp-note error">${esc(e.message)} - nothing was changed.</div>`;
            updateCount();
        }
    }

    // ------------------------------------------------------------------ init
    function bind() {
        $('dc-preset').addEventListener('change', applyPreset);
        $('dc-model').addEventListener('change', () => { $('dc-preset').value = ''; renderFields([]); });
        $('dc-check').addEventListener('click', runCheck);
        $('dc-groups').addEventListener('change', onGroupsInput);
        $('dc-groups').addEventListener('input', (e) => { if (e.target.hasAttribute('data-keep-text')) onGroupsInput(e); });
        $('dc-filter').addEventListener('input', renderGroups);
        $('dc-select-all').addEventListener('click', () => { st.groups.forEach((s) => { s.selected = true; }); renderGroups(); });
        $('dc-select-none').addEventListener('click', () => { st.groups.forEach((s) => { s.selected = false; }); renderGroups(); });
        $('dc-download').addEventListener('click', downloadPlan);
        $('dc-apply').addEventListener('click', apply);
    }

    window.data_consistency_init = async function () {
        bind();
        try {
            st.meta = await api('GET');
        } catch (e) {
            const box = $('dc-auth');
            box.classList.remove('imp-hidden');
            box.textContent = e.status === 401 || e.status === 403
                ? 'This tool is for editors: log in with an account that may change manuscripts.'
                : `Could not load the tool: ${e.message}`;
            return;
        }
        renderModels();
        const params = new URLSearchParams(location.search);
        const presetIndex = st.meta.presets.findIndex((p) => p.model === (params.get('model') || 'Clla'));
        $('dc-preset').value = String(Math.max(presetIndex, 0));
        applyPreset();
    };
})();
