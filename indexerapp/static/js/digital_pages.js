// Digital page number assign (/static/page.html?p=digital_pages).
// Backend: DigitalPageAssignView (/digital-pages/), logic in indexerapp/digital_pages.py.
// The simulation runs on the server with the same code as "Apply", so the preview
// is exactly what gets written.

(function () {
    const API = () => `${pageRoot}/digital-pages/`;
    const STATUS_LABELS = {
        new: 'new', same: 'unchanged', change: 'overwrite', keep: 'kept (differs)',
        unmapped: 'not understood', out_of_range: 'out of range', empty: 'no reference',
    };

    const st = {
        overview: [],
        ms: null,            // GET ?manuscript_uuid response
        mode: 'foliation',
        anchors: [],         // [{where, dpn}]
        tables: new Set(),
        overwrite: false,
        sim: null,           // last simulation response
        simParamsKey: '',    // params of the last successful simulation
        pages: [],           // [{label, image, full}] for IIIF / gallery
        pageCount: null,
        page: 1,
        lastBackup: null,
        simTimer: null,
        simSeq: 0,
    };

    const $ = (id) => document.getElementById(id);
    const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));

    async function api(method, params, body) {
        const url = new URL(API(), location.href);
        Object.entries(params || {}).forEach(([k, v]) => url.searchParams.set(k, v));
        const resp = await fetch(url.toString(), {
            method,
            credentials: 'same-origin',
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

    // ------------------------------------------------------------------ overview
    async function loadOverview() {
        try {
            const data = await api('GET', { overview: 1 });
            st.overview = data.manuscripts || [];
            renderOverview();
        } catch (e) {
            const box = $('dp-auth');
            box.style.display = '';
            box.textContent = e.status === 401 || e.status === 403
                ? 'This tool is for editors: log in with an account that may change content.'
                : `Could not load manuscripts: ${e.message}`;
        }
    }

    function renderOverview() {
        const q = $('dp-ms-filter').value.trim().toLowerCase();
        const onlyMissing = $('dp-only-missing').checked;
        const rows = st.overview.filter((m) => {
            if (onlyMissing && !m.missing) return false;
            return !q || `${m.name} ${m.rism_id || ''}`.toLowerCase().includes(q);
        });
        $('dp-ms-count').textContent = `${rows.length} of ${st.overview.length}`;
        $('dp-ms-table').querySelector('tbody').innerHTML = rows.map((m) => `
            <tr class="dp-clickable" data-uuid="${esc(m.uuid)}">
                <td><b>${esc(m.rism_id || '')}</b> ${esc(m.name)}</td>
                <td>${esc(m.viewer)}</td>
                <td>${esc(m.foliation_or_pagination || '?')}</td>
                <td>${m.with_where}</td>
                <td>${m.with_dpn}</td>
                <td>${m.missing ? `<b>${m.missing}</b>` : '0'}</td>
                <td><button class="dp-btn-light">open</button></td>
            </tr>`).join('') || '<tr><td colspan="7" class="dp-muted">No manuscripts</td></tr>';
    }

    // ------------------------------------------------------------- manuscript
    async function openManuscript(uuid) {
        $('dp-ms-panel').style.display = '';
        $('dp-viewer').innerHTML = '<div class="dp-empty">Loading…</div>';
        const data = await api('GET', { manuscript_uuid: uuid });
        st.ms = data;
        st.sim = null;
        st.simParamsKey = '';
        st.lastBackup = null;
        $('dp-download-backup').style.display = 'none';
        $('dp-undo').style.display = 'none';
        $('dp-apply-msg').innerHTML = '';
        const ms = data.manuscript;

        const url = new URL(location.href);
        url.searchParams.set('manuscript_uuid', ms.uuid);
        history.replaceState(null, '', url.toString());

        $('dp-ms-title').textContent = `${ms.rism_id || ''} ${ms.name}`.trim();
        $('dp-ms-meta').textContent = `viewer: ${ms.viewer} · numbering in the record: ${ms.foliation_or_pagination || 'not set'}`;
        $('dp-ms-link').href = `${pageRoot}/static/page.html?p=manuscript&manuscript_uuid=${encodeURIComponent(ms.uuid)}`;

        st.mode = data.detected_mode;
        document.querySelectorAll('input[name=dp-mode]').forEach((r) => { r.checked = r.value === st.mode; });
        $('dp-mode-note').textContent = ms.foliation_or_pagination
            ? `from the manuscript record (${ms.foliation_or_pagination})`
            : 'not set in the manuscript record: guessed from the references';

        // tables with rows
        const counts = {};
        data.rows.forEach((r) => {
            const c = counts[r.table] || (counts[r.table] = { total: 0, where: 0, dpn: 0 });
            c.total++;
            if (r.where_from) c.where++;
            if (r.dpn != null) c.dpn++;
        });
        st.tables = new Set(Object.keys(counts));
        $('dp-tables').innerHTML = Object.entries(data.tables).filter(([k]) => counts[k]).map(([k, label]) => `
            <label style="display:block"><input type="checkbox" class="dp-table-cb" value="${k}" checked>
            ${esc(label)} <span class="dp-muted">(${counts[k].total} rows, ${counts[k].where} with reference,
            ${counts[k].dpn ? `<b style="color:#a33">${counts[k].dpn} already with digital page</b>` : 'none with digital page'})</span></label>`).join('');
        const filterTable = $('dp-filter-table');
        filterTable.innerHTML = '<option value="">all</option>' + Object.entries(data.tables)
            .filter(([k]) => counts[k]).map(([k, label]) => `<option value="${k}">${esc(label)}</option>`).join('');

        const existing = Object.values(counts).reduce((s, c) => s + c.dpn, 0);
        $('dp-existing-warning').innerHTML = existing
            ? `<div class="dp-warn"><b>${existing} rows of this manuscript already have a digital page number.</b>
               By default only empty ones are filled; rows whose current value differs from the computed one are listed
               as “kept (differs)”. Check them before choosing “overwrite”.</div>`
            : '<div class="dp-ok">No row of this manuscript has a digital page number yet.</div>';

        st.overwrite = false;
        document.querySelectorAll('input[name=dp-overwrite]').forEach((r) => { r.checked = r.value === '0'; });

        st.anchors = [];
        // Start from existing values when there are any (one anchor per offset), otherwise one empty anchor.
        const derived = anchorsFromExisting(data.rows);
        st.anchors = derived.length ? derived : [{ where: firstReference(data.rows), dpn: '' }];
        renderAnchors();
        $('dp-anchor-msg').textContent = derived.length
            ? `Anchors read from the ${existing} existing values (one per change of offset).`
            : 'Enter the digital page of one folio you can see in the viewer.';

        await loadViewer();
        scheduleSimulation(0);
    }

    function firstReference(rows) {
        const r = rows.find((x) => x.table === 'content' && x.where_from) || rows.find((x) => x.where_from);
        return r ? r.where_from : '';
    }

    function anchorsFromExisting(rows) {
        const points = rows
            .filter((r) => r.dpn != null && r.where_from)
            .map((r) => ({ pos: whereInMsPosition(r.where_from, st.mode), where: r.where_from, dpn: r.dpn }))
            .filter((p) => p.pos != null)
            .sort((a, b) => a.pos - b.pos);
        const anchors = [];
        let offset = null;
        points.forEach((p) => {
            if (p.dpn - p.pos !== offset) {
                offset = p.dpn - p.pos;
                anchors.push({ where: p.where, dpn: p.dpn });
            }
        });
        return anchors.length > 30 ? [] : anchors;
    }

    // ----------------------------------------------------------------- viewer
    async function loadViewer() {
        const ms = st.ms.manuscript;
        st.pages = [];
        st.pageCount = null;
        $('dp-viewer-warning').innerHTML = '';
        if (ms.viewer === 'iiif') {
            try {
                const manifest = await (await fetch(ms.iiif_manifest_url)).json();
                st.manifest = manifest;
                st.pages = iiifPages(manifest);
                st.pageCount = st.pages.length;
                const labelled = st.pages.filter((p) => p.label).length;
                $('dp-viewer-warning').innerHTML = `<div class="dp-note">IIIF manifest: ${st.pages.length} canvases, `
                    + `${labelled ? `${labelled} with a label` : '<b>no canvas labels</b> (links by label cannot work here)'}.</div>`;
            } catch (e) {
                $('dp-viewer-warning').innerHTML = `<div class="dp-danger">The IIIF manifest could not be loaded (${esc(e.message)}).
                    You can still assign numbers, but without a preview.</div>`;
            }
        } else if (ms.viewer === 'gallery') {
            st.pages = st.ms.images.map((img) => ({ label: img.name, image: img.image_url, full: img.image_url }));
            st.pageCount = st.pages.length;
            $('dp-viewer-warning').innerHTML = `<div class="dp-note">Gallery: ${st.pages.length} images, in the order they are shown on the manuscript page.</div>`;
        } else if (ms.viewer === 'pdf') {
            $('dp-viewer-warning').innerHTML = '<div class="dp-note">PDF: the digital page is the page number of the PDF file.</div>';
        } else {
            $('dp-viewer-warning').innerHTML = `<div class="dp-warn">This manuscript has ${ms.viewer === 'image' ? 'a single image' : 'no digital copy'}:
                the numbers can be assigned, but the links will have nothing to open until a digital copy is attached.</div>`;
        }
        $('dp-page-total').textContent = st.pageCount ? `/ ${st.pageCount}` : '';
        const first = st.anchors.find((a) => parseInt(a.dpn, 10) > 0);
        showPage(first ? parseInt(first.dpn, 10) : 1);
    }

    function iiifPages(manifest) {
        const canvases = (manifest.items && manifest.items.length && manifest.items)
            || (manifest.sequences && manifest.sequences[0] && manifest.sequences[0].canvases) || [];
        return canvases.map((c) => {
            let service = null;
            let resource = null;
            if (c.items) { // v3
                const body = c.items[0] && c.items[0].items && c.items[0].items[0] && c.items[0].items[0].body;
                if (body) {
                    resource = body.id || body['@id'];
                    const svc = Array.isArray(body.service) ? body.service[0] : body.service;
                    if (svc) service = svc.id || svc['@id'];
                }
            } else if (c.images && c.images[0]) { // v2
                const res = c.images[0].resource || {};
                resource = res['@id'] || res.id;
                const svc = Array.isArray(res.service) ? res.service[0] : res.service;
                if (svc) service = svc['@id'] || svc.id;
            }
            service = service ? service.replace(/\/info\.json$/, '').replace(/\/$/, '') : null;
            return {
                label: labelText(c.label),
                image: service ? `${service}/full/!1000,1000/0/default.jpg` : resource,
                full: service ? `${service}/full/max/0/default.jpg` : resource,
            };
        });
    }

    function labelText(label) {
        if (label == null) return '';
        if (typeof label === 'string') return label;
        if (Array.isArray(label)) return label.length ? labelText(label[0]) : '';
        if (label['@value'] != null) return String(label['@value']);
        const v = label[Object.keys(label)[0]];
        return Array.isArray(v) && v.length ? String(v[0]) : '';
    }

    function showPage(n) {
        n = Math.max(1, parseInt(n, 10) || 1);
        if (st.pageCount) n = Math.min(n, st.pageCount);
        st.page = n;
        $('dp-page').value = n;
        const viewer = $('dp-viewer');
        const ms = st.ms && st.ms.manuscript;
        $('dp-page-label').textContent = '';
        $('dp-page-open').style.display = 'none';
        if (!ms) return;
        if (ms.viewer === 'pdf') {
            viewer.innerHTML = `<iframe src="${esc(ms.pdf_url)}#page=${n}"></iframe>`;
            $('dp-page-open').href = `${ms.pdf_url}#page=${n}`;
            $('dp-page-open').style.display = '';
        } else if (st.pages.length) {
            const p = st.pages[n - 1];
            viewer.innerHTML = p && p.image
                ? `<img src="${esc(p.image)}" alt="digital page ${n}">`
                : '<div class="dp-empty">No image for this page</div>';
            $('dp-page-label').textContent = p && p.label ? `label: “${p.label}”` : 'no label';
            if (p && p.full) { $('dp-page-open').href = p.full; $('dp-page-open').style.display = ''; }
        } else if (ms.viewer === 'image' && ms.image_url) {
            viewer.innerHTML = `<img src="${esc(ms.image_url)}" alt="">`;
        } else {
            viewer.innerHTML = '<div class="dp-empty">No preview available</div>';
        }
        renderPageRows();
    }

    function effectivePage(r) {
        if (r.status === 'keep' || r.status === 'same') return r.dpn;
        if (r.status === 'new' || r.status === 'change') return r.new_dpn;
        return null;
    }

    function renderPageRows() {
        const box = $('dp-page-rows');
        if (!st.sim) { box.innerHTML = '<div class="dp-muted">Run a simulation (enter an anchor) to see what lands on this page.</div>'; return; }
        const rows = st.sim.rows.filter((r) => effectivePage(r) === st.page);
        box.innerHTML = rows.length ? `<table class="dp-table"><tbody>${rows.map((r) => `
            <tr><td>${esc(r.table_label)}</td><td>${esc(r.sequence ?? '')}</td><td><b>${esc(r.where_from)}</b>${r.where_to && r.where_to !== r.where_from ? ' – ' + esc(r.where_to) : ''}</td>
            <td>${esc(r.description)}</td></tr>`).join('')}</tbody></table>`
            : '<div class="dp-muted">No row starts on this page.</div>';
    }

    // ---------------------------------------------------------------- anchors
    function renderAnchors() {
        $('dp-anchors').querySelector('tbody').innerHTML = st.anchors.map((a, i) => `
            <tr class="dp-anchor-row" data-i="${i}">
                <td><input type="text" class="dp-a-where" value="${esc(a.where)}" placeholder="e.g. 7v"></td>
                <td><input type="number" min="1" class="dp-a-dpn" value="${esc(a.dpn)}" placeholder="e.g. 24"></td>
                <td class="dp-flex">
                    <button class="dp-btn-light dp-a-current" title="Set to the page shown in the viewer">= shown page</button>
                    <button class="dp-btn-light dp-a-show" title="Show this page in the viewer">show</button>
                    <button class="dp-btn-light dp-a-del" title="Remove">&times;</button>
                </td>
            </tr>`).join('');
    }

    function suggestFromLabels() {
        if (!st.pages.length) { $('dp-anchor-msg').textContent = 'No IIIF canvases / gallery images to read labels from.'; return; }
        const anchors = [];
        let offset = null;
        let parsed = 0;
        st.pages.forEach((p, i) => {
            const m = String(p.label || '').match(/(?:^|[\s.(])(\d+)\s*([rv])\b/i);
            const pos = st.mode === 'foliation'
                ? (m ? 2 * parseInt(m[1], 10) - (m[2].toLowerCase() === 'r' ? 1 : 0) : null)
                : whereInMsPosition(p.label, 'pagination');
            if (pos == null) return;
            parsed++;
            const dpn = i + 1;
            if (dpn - pos !== offset) {
                offset = dpn - pos;
                anchors.push({ where: st.mode === 'foliation' ? `${Math.ceil(pos / 2)}${pos % 2 ? 'r' : 'v'}` : String(pos), dpn });
            }
        });
        if (!anchors.length) {
            $('dp-anchor-msg').textContent = 'No folio / page numbers found in the labels: set an anchor by hand.';
            return;
        }
        if (anchors.length > 40) {
            $('dp-anchor-msg').textContent = `Labels give ${anchors.length} different offsets: too irregular to use automatically.`;
            return;
        }
        st.anchors = anchors;
        renderAnchors();
        $('dp-anchor-msg').textContent = `${parsed} labels understood, ${anchors.length} anchor(s) proposed. Check them in the viewer.`;
        scheduleSimulation(0);
    }

    // ------------------------------------------------------------- simulation
    function params() {
        return {
            manuscript_uuid: st.ms.manuscript.uuid,
            mode: st.mode,
            anchors: st.anchors.filter((a) => String(a.where).trim() && String(a.dpn).trim())
                .map((a) => ({ where: String(a.where).trim(), dpn: parseInt(a.dpn, 10) })),
            tables: Array.from(st.tables),
            overwrite: st.overwrite,
            max_dpn: st.pageCount || null,
        };
    }

    function scheduleSimulation(delay = 400) {
        clearTimeout(st.simTimer);
        $('dp-apply').disabled = true;
        st.simTimer = setTimeout(runSimulation, delay);
    }

    async function runSimulation() {
        if (!st.ms) return;
        const p = params();
        const seq = ++st.simSeq;
        $('dp-sim-error').innerHTML = '';
        if (!p.anchors.length) {
            st.sim = null;
            $('dp-summary').innerHTML = '<div class="dp-muted">Enter at least one anchor.</div>';
            renderRows();
            renderPageRows();
            return;
        }
        if (!p.tables.length) {
            st.sim = null;
            $('dp-summary').innerHTML = '<div class="dp-muted">Select at least one table.</div>';
            renderRows();
            return;
        }
        try {
            const data = await api('POST', null, { action: 'simulate', ...p });
            if (seq !== st.simSeq) return;
            st.sim = data;
            st.simParamsKey = JSON.stringify(p);
            renderSummary();
            renderRows();
            renderPageRows();
            $('dp-apply').disabled = !data.to_write;
        } catch (e) {
            if (seq !== st.simSeq) return;
            st.sim = null;
            $('dp-sim-error').innerHTML = `<div class="dp-danger">${esc(e.message)}</div>`;
            $('dp-summary').innerHTML = '';
            renderRows();
            renderPageRows();
        }
    }

    function renderSummary() {
        const cols = ['new', 'change', 'keep', 'same', 'unmapped', 'out_of_range', 'empty'];
        const s = st.sim.summary;
        const totals = {};
        const body = Object.entries(s).map(([, t]) => {
            cols.forEach((c) => { totals[c] = (totals[c] || 0) + (t[c] || 0); });
            return `<tr><td>${esc(t.label)}</td>${cols.map((c) => `<td>${t[c] || ''}</td>`).join('')}<td>${t.total}</td></tr>`;
        }).join('');
        const problems = (totals.unmapped || 0) + (totals.out_of_range || 0);
        $('dp-summary').innerHTML = `
            <table class="dp-table dp-summary"><thead><tr><th>Table</th>${cols.map((c) => `<th><span class="dp-status dp-s-${c}">${STATUS_LABELS[c]}</span></th>`).join('')}<th>rows</th></tr></thead>
            <tbody>${body}</tbody></table>
            <div class="${st.sim.to_write ? 'dp-ok' : 'dp-note'}"><b>${st.sim.to_write}</b> rows will be written
            (${totals.new || 0} new${st.overwrite ? `, <b style="color:#a33">${totals.change || 0} overwritten</b>` : ''}).
            ${totals.keep ? `${totals.keep} rows keep a different existing value.` : ''}</div>
            ${problems ? `<div class="dp-warn">${problems} rows get no number (not understood or out of range): see the “status” filter below.
               A reference that is not a plain folio/page (e.g. “Ir”, “plat supérieur”) needs its own anchor with exactly that text.</div>` : ''}`;
    }

    function renderRows() {
        const tbody = $('dp-rows').querySelector('tbody');
        if (!st.sim) { tbody.innerHTML = ''; $('dp-rows-count').textContent = ''; return; }
        const t = $('dp-filter-table').value;
        const s = $('dp-filter-status').value;
        const q = $('dp-filter-text').value.trim().toLowerCase();
        const rows = st.sim.rows.filter((r) => (!t || r.table === t)
            && (!s || (s === 'write' ? r.write : r.status === s))
            && (!q || `${r.where_from} ${r.where_to} ${r.description}`.toLowerCase().includes(q)));
        const shown = rows.slice(0, 2000);
        $('dp-rows-count').textContent = `${rows.length} rows${rows.length > shown.length ? ` (first ${shown.length} shown)` : ''}`;
        tbody.innerHTML = shown.map((r) => {
            const idx = st.sim.rows.indexOf(r);
            return `<tr class="dp-clickable" data-idx="${idx}">
                <td>${esc(r.table_label)}</td><td>${esc(r.sequence ?? '')}</td>
                <td><b>${esc(r.where_from)}</b>${r.where_to && r.where_to !== r.where_from ? ' – ' + esc(r.where_to) : ''}</td>
                <td>${r.dpn ?? ''}</td>
                <td>${r.new_dpn ?? ''}</td>
                <td><span class="dp-status dp-s-${r.status}">${STATUS_LABELS[r.status] || r.status}</span></td>
                <td class="dp-muted">${esc(r.rule)}</td>
                <td>${esc(r.description)}</td>
                <td>${r.where_from ? '<button class="dp-btn-light dp-row-anchor" title="This row is on the page shown in the viewer">anchor</button>' : ''}</td>
            </tr>`;
        }).join('');
    }

    // ------------------------------------------------------------------ apply
    async function apply() {
        const p = params();
        if (!st.sim || JSON.stringify(p) !== st.simParamsKey) { scheduleSimulation(0); return; }
        const s = Object.values(st.sim.summary).reduce((acc, t) => {
            acc.new += t.new || 0; acc.change += t.change || 0; return acc;
        }, { new: 0, change: 0 });
        const ms = st.ms.manuscript;
        let msg = `Write digital page numbers for ${ms.rism_id || ms.name}?\n\n`
            + `${s.new} empty values will be filled.\n`;
        if (st.overwrite) msg += `${s.change} EXISTING values will be OVERWRITTEN.\n`;
        msg += `\nAnchors: ${p.anchors.map((a) => `${a.where}=${a.dpn}`).join(', ')}\n`
            + 'The previous values are downloaded as a backup file.';
        if (!confirm(msg)) return;
        if (st.overwrite && s.change && !confirm(`Really overwrite ${s.change} existing values?`)) return;

        $('dp-apply').disabled = true;
        try {
            const data = await api('POST', null, { action: 'apply', confirm: true, ...p });
            st.lastBackup = {
                manuscript_uuid: ms.uuid, manuscript: `${ms.rism_id || ''} ${ms.name}`.trim(),
                applied_at: new Date().toISOString(), mode: p.mode, anchors: p.anchors, overwrite: p.overwrite,
                previous: data.previous,
            };
            downloadBackup();
            $('dp-download-backup').style.display = '';
            $('dp-undo').style.display = '';
            $('dp-apply-msg').innerHTML = `<div class="dp-ok">Written: ${data.written} rows. Backup of the previous values downloaded.
                <a style="color:blue" target="_blank" href="${pageRoot}/static/page.html?p=manuscript&manuscript_uuid=${encodeURIComponent(ms.uuid)}">Check the links on the manuscript page</a>.</div>`;
            await refreshAfterWrite();
        } catch (e) {
            $('dp-apply-msg').innerHTML = `<div class="dp-danger">Not written: ${esc(e.message)}</div>`;
            $('dp-apply').disabled = false;
        }
    }

    function downloadBackup() {
        if (!st.lastBackup) return;
        const b = st.lastBackup;
        const name = `digital_pages_backup_${(b.manuscript || 'ms').replace(/[^\w.-]+/g, '_')}_${b.applied_at.replace(/[:.]/g, '-')}.json`;
        const url = URL.createObjectURL(new Blob([JSON.stringify(b, null, 1)], { type: 'application/json' }));
        const a = document.createElement('a');
        a.href = url;
        a.download = name;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    async function restore(backup) {
        if (!backup || !Array.isArray(backup.previous)) { alert('This is not a backup file of this tool.'); return; }
        if (!st.ms || backup.manuscript_uuid !== st.ms.manuscript.uuid) {
            if (!confirm(`The backup belongs to “${backup.manuscript}”. Open that manuscript and restore it?`)) return;
            await openManuscript(backup.manuscript_uuid);
        }
        if (!confirm(`Restore ${backup.previous.length} previous values from ${backup.applied_at}?\n`
            + 'Rows changed again since then are left alone.')) return;
        try {
            const data = await api('POST', null, { action: 'restore', manuscript_uuid: backup.manuscript_uuid, previous: backup.previous });
            $('dp-apply-msg').innerHTML = `<div class="dp-ok">Restored ${data.restored} rows${data.skipped ? `, ${data.skipped} skipped (changed again or deleted)` : ''}.</div>`;
            await refreshAfterWrite();
        } catch (e) {
            $('dp-apply-msg').innerHTML = `<div class="dp-danger">Restore failed: ${esc(e.message)}</div>`;
        }
    }

    async function refreshAfterWrite() {
        const data = await api('GET', { manuscript_uuid: st.ms.manuscript.uuid });
        st.ms.rows = data.rows;
        loadOverview();
        scheduleSimulation(0);
    }

    // ------------------------------------------------------------------- wiring
    function bind() {
        $('dp-ms-filter').addEventListener('input', renderOverview);
        $('dp-only-missing').addEventListener('change', renderOverview);
        $('dp-ms-table').addEventListener('click', (e) => {
            const tr = e.target.closest('tr[data-uuid]');
            if (tr) openManuscript(tr.dataset.uuid).then(() => $('dp-ms-panel').scrollIntoView({ behavior: 'smooth' }));
        });

        $('dp-prev').addEventListener('click', () => showPage(st.page - 1));
        $('dp-next').addEventListener('click', () => showPage(st.page + 1));
        $('dp-page').addEventListener('change', (e) => showPage(e.target.value));

        document.querySelectorAll('input[name=dp-mode]').forEach((r) => r.addEventListener('change', () => {
            st.mode = r.value; scheduleSimulation(0);
        }));
        document.querySelectorAll('input[name=dp-overwrite]').forEach((r) => r.addEventListener('change', () => {
            st.overwrite = r.value === '1';
            if (st.overwrite) $('dp-apply-msg').innerHTML = '<div class="dp-danger">Overwrite is on: existing digital page numbers that differ will be replaced.</div>';
            else $('dp-apply-msg').innerHTML = '';
            scheduleSimulation(0);
        }));
        $('dp-tables').addEventListener('change', () => {
            st.tables = new Set(Array.from(document.querySelectorAll('.dp-table-cb:checked')).map((c) => c.value));
            scheduleSimulation(0);
        });

        const anchorsBody = $('dp-anchors').querySelector('tbody');
        anchorsBody.addEventListener('input', (e) => {
            const tr = e.target.closest('tr[data-i]');
            if (!tr) return;
            const a = st.anchors[tr.dataset.i];
            if (e.target.classList.contains('dp-a-where')) a.where = e.target.value;
            if (e.target.classList.contains('dp-a-dpn')) a.dpn = e.target.value;
            scheduleSimulation();
        });
        anchorsBody.addEventListener('click', (e) => {
            const tr = e.target.closest('tr[data-i]');
            if (!tr) return;
            const i = parseInt(tr.dataset.i, 10);
            if (e.target.classList.contains('dp-a-del')) { st.anchors.splice(i, 1); renderAnchors(); scheduleSimulation(0); }
            if (e.target.classList.contains('dp-a-current')) { st.anchors[i].dpn = st.page; renderAnchors(); scheduleSimulation(0); }
            if (e.target.classList.contains('dp-a-show') && parseInt(st.anchors[i].dpn, 10) > 0) showPage(st.anchors[i].dpn);
        });
        $('dp-add-anchor').addEventListener('click', () => { st.anchors.push({ where: '', dpn: st.page }); renderAnchors(); });
        $('dp-suggest').addEventListener('click', suggestFromLabels);

        ['dp-filter-table', 'dp-filter-status'].forEach((id) => $(id).addEventListener('change', renderRows));
        $('dp-filter-text').addEventListener('input', renderRows);
        $('dp-rows').addEventListener('click', (e) => {
            const tr = e.target.closest('tr[data-idx]');
            if (!tr) return;
            const r = st.sim.rows[parseInt(tr.dataset.idx, 10)];
            if (e.target.classList.contains('dp-row-anchor')) {
                const existing = st.anchors.find((a) => String(a.where).trim().toLowerCase() === r.where_from.toLowerCase());
                if (existing) existing.dpn = st.page; else st.anchors.push({ where: r.where_from, dpn: st.page });
                renderAnchors();
                $('dp-anchor-msg').textContent = `Anchor ${r.where_from} = page ${st.page} set.`;
                scheduleSimulation(0);
                return;
            }
            const page = effectivePage(r) || r.new_dpn;
            if (page) showPage(page);
        });

        $('dp-apply').addEventListener('click', apply);
        $('dp-download-backup').addEventListener('click', downloadBackup);
        $('dp-undo').addEventListener('click', () => restore(st.lastBackup));
        $('dp-restore-file').addEventListener('change', async (e) => {
            const file = e.target.files[0];
            e.target.value = '';
            if (!file) return;
            try { await restore(JSON.parse(await file.text())); } catch (err) { alert(`Cannot read the file: ${err.message}`); }
        });
    }

    window.digital_pages_init = async function () {
        bind();
        await loadOverview();
        const uuid = new URLSearchParams(location.search).get('manuscript_uuid');
        if (uuid) {
            try { await openManuscript(uuid); } catch (e) { $('dp-auth').style.display = ''; $('dp-auth').textContent = e.message; }
        }
    };
})();
