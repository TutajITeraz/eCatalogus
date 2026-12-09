// Data import page (/static/page.html?p=importer).
//
// The column definitions come from the server (/import/spec/, built from
// indexerapp/csv_import.py), so the templates, this page and the importer itself
// always agree. The browser only checks the structure of the file (columns,
// numbers, yes/no values ...); "Check against the database" runs the real
// import as a dry run, and "Import" runs it for real. Both are all-or-nothing.

const IMP = {
    spec: null,
    tables: {},
    table: null,          // current table key
    fields: [],           // columns of the uploaded file
    rows: [],             // parsed rows (objects)
    fileName: '',
    detected: null,
    manuscript: null,     // {id, text}
    contributor: null,
    clientErrors: [],
    badCells: new Set(),  // "rowIndex:column"
    done: false,
    busy: false,
};

const IMP_PREVIEW_LIMIT = 500;
const IMP_HANDOFF_KEY = 'importer_pending_csv';

function impEl(id) { return document.getElementById(id); }

function impEscape(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

function impNote(kind, html) {
    return `<div class="imp-note ${kind}">${html}</div>`;
}

function impList(items, limit = 60) {
    const shown = items.slice(0, limit).map((item) => `<li>${impEscape(item)}</li>`).join('');
    const more = items.length > limit ? `<li>… and ${items.length - limit} more</li>` : '';
    return `<div class="imp-errors"><ul>${shown}${more}</ul></div>`;
}

function impToggle(id, show) { impEl(id).classList.toggle('imp-hidden', !show); }

function impGetCookie(name) {
    const cookies = document.cookie ? document.cookie.split(';') : [];
    for (const raw of cookies) {
        const cookie = raw.trim();
        const eq = cookie.indexOf('=');
        const cookieName = cookie.substring(0, eq);
        // Instances name the CSRF cookie '<instance>_csrftoken', so 'csrftoken' matches either form.
        if (cookieName === name || (name === 'csrftoken' && cookieName.endsWith('_csrftoken'))) {
            return decodeURIComponent(cookie.substring(eq + 1));
        }
    }
    return '';
}
// Kept under its old name: other scripts loaded on the same page call getCookie().
if (typeof window.getCookie !== 'function') { window.getCookie = impGetCookie; }

// ------------------------------------------------------------------ spec / type

function impCurrent() { return IMP.tables[IMP.table]; }

function impKnownColumns(table) {
    const names = new Set();
    table.columns.forEach((col) => { names.add(col.name); (col.aliases || []).forEach((a) => names.add(a)); });
    return names;
}

function impColumnFor(table, field) {
    return table.columns.find((col) => col.name === field || (col.aliases || []).includes(field));
}

function impRenderTableInfo() {
    const table = impCurrent();
    if (!table) return;

    impEl('imp-table-desc').textContent = table.description;
    impEl('imp-template').href = pageRoot + `/import/template/${encodeURIComponent(table.key)}/`;

    const mainOnly = impEl('imp-main-only');
    if (!table.writable_here) {
        mainOnly.innerHTML = `<b>${impEscape(table.label)}</b> is a shared vocabulary kept in eCatalogus. On this site it is read-only
            and arrives with the regular synchronisation; add new entries in eCatalogus.`;
        mainOnly.classList.remove('imp-hidden');
    } else {
        mainOnly.classList.add('imp-hidden');
    }

    const kindLabel = { text: 'text', int: 'whole number', decimal: 'number', float: 'number', bool: 'yes / no',
        choice: 'one of a list', ref: 'name of an existing entry', uuid: 'UUID', manuscript: 'manuscript UUID',
        music_notation: 'notation name', edition_index: 'edition reference', doi: 'DOI (10.xxxx/...)' };
    const rows = table.columns.map((col) => {
        const badges = [];
        if (col.required) badges.push('<span class="imp-badge req">required</span>');
        let detail = col.help || '';
        if (col.choices) detail += ` Allowed: ${col.choices.map((c) => `<code>${impEscape(c)}</code>`).join(' ')}`;
        if (col.max_length) detail += ` <span class="imp-muted">(max. ${col.max_length} characters)</span>`;
        if (col.aliases && col.aliases.length) detail += ` <span class="imp-muted">Also accepted as: ${col.aliases.map(impEscape).join(', ')}.</span>`;
        return `<tr>
            <td><code>${impEscape(col.name)}</code> ${badges.join(' ')}</td>
            <td style="white-space:nowrap">${impEscape(kindLabel[col.kind] || col.kind)}${col.lookup ? `<div class="imp-muted">${impEscape(col.lookup)}</div>` : ''}</td>
            <td>${detail}</td>
            <td>${col.example ? `<code>${impEscape(col.example)}</code>` : ''}</td>
        </tr>`;
    }).join('');
    impEl('imp-columns').innerHTML = `<thead><tr><th>Column</th><th>Value</th><th>Meaning</th><th>Example</th></tr></thead><tbody>${rows}</tbody>`;
}

function impDetectTable(fields) {
    // Score = known columns minus foreign ones; a tie (small tables share column names
    // such as "genre" or "where_in_ms_from") goes to the table whose columns the file covers best.
    let best = null;
    let bestScore = 0;
    let bestCoverage = 0;
    Object.values(IMP.tables).forEach((table) => {
        const known = impKnownColumns(table);
        const ignored = new Set(table.ignored || []);
        let score = 0;
        let matched = 0;
        fields.forEach((field) => {
            if (known.has(field)) matched += 1;
            if (known.has(field) && field !== 'uuid') score += 2;
            else if (ignored.has(field) || field === 'uuid') score += 0;
            else score -= 1;
        });
        const coverage = matched / table.columns.length;
        if (score > bestScore || (score === bestScore && score > 0 && coverage > bestCoverage)) {
            bestScore = score; bestCoverage = coverage; best = table.key;
        }
    });
    return best;
}

// ------------------------------------------------------------------ file

function impReadFile(file) {
    if (!file) return;
    if (!/\.csv$/i.test(file.name) && file.type && !/csv|text/.test(file.type)) {
        impEl('imp-file-report').innerHTML = impNote('error', `“${impEscape(file.name)}” does not look like a .csv file.`);
        return;
    }
    const reader = new FileReader();
    reader.onload = (event) => impLoadCsv(event.target.result, file.name);
    reader.readAsText(file, 'utf-8');
}

function impLoadCsv(text, fileName) {
    const parsed = Papa.parse(text, {
        header: true,
        skipEmptyLines: 'greedy',
        transformHeader: (header) => header.replace(/^﻿/, '').trim(),
    });

    IMP.fileName = fileName;
    IMP.fields = (parsed.meta.fields || []).filter((field) => field !== '');
    IMP.rows = parsed.data
        .map((row) => {
            const clean = {};
            IMP.fields.forEach((field) => { clean[field] = row[field] == null ? '' : String(row[field]); });
            return clean;
        })
        .filter((row) => Object.values(row).some((value) => value.trim() !== ''));
    IMP.done = false;

    impEl('imp-drop-title').textContent = `${fileName} - ${IMP.rows.length} row${IMP.rows.length === 1 ? '' : 's'}`;
    impEl('imp-drop-sub').textContent = 'Drop or click to choose another file.';

    if (!IMP.fields.length || !IMP.rows.length) {
        impEl('imp-file-report').innerHTML = impNote('error', 'The file has no header row or no data rows.');
        impRefreshState();
        return;
    }

    IMP.detected = impDetectTable(IMP.fields);
    if (IMP.detected && IMP.detected !== IMP.table) {
        IMP.table = IMP.detected;
        impEl('imp-table').value = IMP.table;
        impRenderTableInfo();
    }
    impValidate();
}

function impValidate() {
    const table = impCurrent();
    const report = [];
    IMP.clientErrors = [];
    IMP.badCells = new Set();
    impEl('imp-result').innerHTML = '';

    if (!IMP.rows.length) { impRefreshState(); return; }

    if (IMP.detected === table.key) {
        report.push(impNote('info', `Recognised as <b>${impEscape(table.label)}</b> from its columns. If that is wrong, change the type in step 1.`));
    } else if (!IMP.detected) {
        report.push(impNote('warn', `The columns do not match any data type. Check the type in step 1 and the header row of the file.`));
    }

    const known = impKnownColumns(table);
    const ignored = new Set(table.ignored || []);
    const unknown = IMP.fields.filter((field) => !known.has(field) && !ignored.has(field));
    const skipped = IMP.fields.filter((field) => ignored.has(field));
    const missing = table.columns.filter((col) => col.required && !IMP.fields.some((f) => f === col.name || (col.aliases || []).includes(f)));

    missing.forEach((col) => IMP.clientErrors.push(`column "${col.name}" is required but missing from the file`));

    IMP.rows.forEach((row, index) => {
        IMP.fields.forEach((field) => {
            const col = impColumnFor(table, field);
            if (!col) return;
            const problem = impCheckValue(col, (row[field] || '').trim());
            if (problem) {
                IMP.clientErrors.push(`row ${index + 1}, column "${field}": ${problem}`);
                IMP.badCells.add(`${index}:${field}`);
            }
        });
    });

    if (unknown.length) {
        report.push(impNote('warn', `These columns are not part of <b>${impEscape(table.label)}</b> and will be ignored: ${unknown.map((u) => `<code>${impEscape(u)}</code>`).join(', ')}.`));
    }
    if (skipped.length) {
        report.push(`<p class="imp-muted">Ignored as usual: ${skipped.map(impEscape).join(', ')}.</p>`);
    }
    if (IMP.clientErrors.length) {
        report.push(impNote('error', `<b>${IMP.clientErrors.length} problem${IMP.clientErrors.length === 1 ? '' : 's'} in the file</b> - fix ${IMP.clientErrors.length === 1 ? 'it' : 'them'} and upload again:${impList(IMP.clientErrors)}`));
    } else {
        report.push(impNote('ok', `The file looks fine: ${IMP.rows.length} row${IMP.rows.length === 1 ? '' : 's'}, ${IMP.fields.length} columns.`));
    }

    impEl('imp-file-report').innerHTML = report.join('');
    impRenderPreview();
    impRefreshState();
}

function impCheckValue(col, value) {
    if (value === '') return col.required ? 'a value is required' : null;
    switch (col.kind) {
        case 'int': return /^-?\d+$/.test(value) ? null : `"${value}" is not a whole number`;
        case 'decimal':
        case 'float': return /^-?\d+([.,]\d+)?$/.test(value) ? null : `"${value}" is not a number`;
        case 'bool': return /^(yes|no|y|n|true|false|1|0|tak|nie)$/i.test(value) ? null : `"${value}" - use yes or no`;
        case 'choice':
            // A decimal comma ("0,5") is accepted as the server accepts it.
            return (col.choices || []).some((c) => [value, value.replace(',', '.')].some((v) => c.toLowerCase() === v.toLowerCase()))
                ? null : `"${value}" is not allowed; use one of: ${(col.choices || []).join(', ')}`;
        case 'uuid':
        case 'manuscript':
            return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value) ? null : `"${value}" is not a UUID`;
        case 'doi': {
            const doi = value.trim().replace(/^(https?:\/\/(dx\.)?doi\.org\/|doi:\s*)/i, '');
            return /^10\.\d{4,9}\/\S+$/.test(doi) ? null : `"${value}" is not a DOI (expected e.g. 10.12345/abc-123)`;
        }
        case 'text':
            return col.max_length && value.length > col.max_length
                ? `too long (${value.length} characters, at most ${col.max_length})` : null;
        default: return null;
    }
}

function impRenderPreview() {
    const shown = IMP.rows.slice(0, IMP_PREVIEW_LIMIT);
    const head = `<thead><tr><th class="num">#</th>${IMP.fields.map((f) => `<th>${impEscape(f)}</th>`).join('')}</tr></thead>`;
    const body = shown.map((row, index) => {
        const rowBad = IMP.fields.some((f) => IMP.badCells.has(`${index}:${f}`));
        const cells = IMP.fields.map((f) => {
            const bad = IMP.badCells.has(`${index}:${f}`) ? ' class="is-bad"' : '';
            return `<td${bad}>${impEscape(row[f])}</td>`;
        }).join('');
        return `<tr${rowBad ? ' class="is-bad"' : ''}><td class="num">${index + 1}</td>${cells}</tr>`;
    }).join('');
    impEl('imp-preview').innerHTML = head + `<tbody>${body}</tbody>`;
    impToggle('imp-preview-title', IMP.rows.length > 0);
    impToggle('imp-preview-wrap', IMP.rows.length > 0);
    impEl('imp-preview-note').textContent = IMP.rows.length > IMP_PREVIEW_LIMIT
        ? `Showing the first ${IMP_PREVIEW_LIMIT} of ${IMP.rows.length} rows; all of them are checked and imported.` : '';
}

// ------------------------------------------------------------------ state

function impMissingTarget() {
    const table = impCurrent();
    const missing = [];
    if (table.needs_manuscript && !IMP.manuscript) missing.push('the manuscript');
    if (table.needs_contributor && !IMP.contributor) missing.push('the data contributor');
    return missing;
}

function impRefreshState() {
    const table = impCurrent();
    const hasFile = IMP.rows.length > 0;

    impEl('imp-target-card').classList.toggle('is-disabled', !hasFile);
    impToggle('imp-ms-field', hasFile && table.needs_manuscript);
    impToggle('imp-contrib-field', hasFile && table.needs_contributor);
    impToggle('imp-update-field', hasFile && table.supports_update);
    impToggle('imp-no-target', hasFile && !table.needs_manuscript && !table.needs_contributor);
    impEl('imp-target-sub').textContent = hasFile
        ? (table.needs_manuscript || table.needs_contributor ? 'Choose where the rows belong.' : 'Nothing to choose for this data type.')
        : 'Upload a file first.';

    const missing = impMissingTarget();
    const ready = hasFile && table.writable_here && !IMP.clientErrors.length && !missing.length && !IMP.done && !IMP.busy;
    impEl('imp-run-card').classList.toggle('is-disabled', !hasFile);
    impEl('imp-check').disabled = !ready;
    impEl('imp-run').disabled = !ready;
    impToggle('imp-reset', hasFile);

    if (hasFile && !IMP.busy && !IMP.done && !impEl('imp-result').dataset.keep) {
        let hint = '';
        if (!table.writable_here) hint = impNote('warn', `${impEscape(table.label)} cannot be imported on this site.`);
        else if (IMP.clientErrors.length) hint = '<p class="imp-muted">Fix the problems listed in step 2 first.</p>';
        else if (missing.length) hint = `<p class="imp-muted">Choose ${missing.join(' and ')} in step 3.</p>`;
        else if (table.supports_update && IMP.fields.includes('uuid') && !impEl('imp-use-uuids').checked) {
            hint = impNote('info', 'The file has a <code>uuid</code> column, but “Update existing rows” is off - every row will be added as a new one.');
        }
        impEl('imp-result').innerHTML = hint;
    }
}

// ------------------------------------------------------------------ send

async function impSend(dryRun) {
    const table = impCurrent();
    if (!dryRun) {
        const what = `${IMP.rows.length} row${IMP.rows.length === 1 ? '' : 's'} of ${table.label}`;
        const where = IMP.manuscript ? ` into “${IMP.manuscript.text}”` : '';
        if (!confirm(`Import ${what}${where}?`)) return;
    }

    IMP.busy = true;
    impRefreshState();
    const result = impEl('imp-result');
    result.dataset.keep = '1';
    result.innerHTML = `<p class="imp-spinner">${dryRun ? 'Checking' : 'Importing'} ${IMP.rows.length} rows… do not close this page.</p>`;

    let payload = null;
    let status = 0;
    try {
        const response = await fetch(pageRoot + `/${table.import_path}`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': impGetCookie('csrftoken') },
            body: JSON.stringify({
                rows: IMP.rows,
                manuscript_uuid: table.needs_manuscript && IMP.manuscript ? IMP.manuscript.id : null,
                contributor: table.needs_contributor && IMP.contributor ? IMP.contributor.id : null,
                use_uuids: table.supports_update && impEl('imp-use-uuids').checked,
                dry_run: dryRun,
            }),
        });
        status = response.status;
        const text = await response.text();
        try { payload = JSON.parse(text); } catch (e) { payload = null; }
    } catch (error) {
        payload = { info: `network error: ${error.message}` };
    }
    IMP.busy = false;

    if (payload && payload.info === 'success') {
        const counts = [];
        if (payload.created) counts.push(`${payload.created} added`);
        if (payload.updated) counts.push(`${payload.updated} updated`);
        const ignored = (payload.ignored_columns || []).length
            ? `<br><span class="imp-muted">Columns ignored: ${payload.ignored_columns.map(impEscape).join(', ')}</span>` : '';
        if (dryRun) {
            result.innerHTML = impNote('ok', `<b>Check passed.</b> Importing would write ${counts.join(', ') || 'nothing'}. Nothing has been saved yet.${ignored}`);
        } else {
            IMP.done = true;
            let link = '';
            if (table.needs_manuscript && IMP.manuscript) {
                link = ` <a href="/static/page.html?p=manuscript&manuscript_uuid=${encodeURIComponent(IMP.manuscript.id)}" style="font-weight:600;color:inherit">Open the manuscript →</a>`;
            }
            result.innerHTML = impNote('ok', `<b>Imported.</b> ${counts.join(', ')}.${link}${ignored}`);
        }
    } else {
        let message;
        if (payload && Array.isArray(payload.errors) && payload.errors.length) {
            message = `<b>${dryRun ? 'The check found' : 'Nothing was imported -'} ${payload.errors.length} problem${payload.errors.length === 1 ? '' : 's'}${dryRun ? '' : ' found'}:</b>${impList(payload.errors, 200)}`;
        } else if (payload && (payload.info || payload.detail)) {
            message = impEscape(String(payload.info || payload.detail).replace(/^error:\s*/, ''));
            if (payload.main_master_url) {
                message += ` <a href="${impEscape(payload.main_master_url)}" target="_blank" rel="noopener" style="font-weight:600;color:inherit">Open ${impEscape(payload.main_master || payload.main_master_url)}</a>`;
            }
        } else if (status === 401) {
            message = 'You have to be logged in to import data.';
        } else if (status === 403) {
            message = 'Your account is not allowed to import this data (or the session expired - reload the page).';
        } else {
            message = `The server did not answer as expected (HTTP ${status}).`;
        }
        result.innerHTML = impNote('error', message);
    }
    impRefreshState();
}

function impReset() {
    IMP.rows = []; IMP.fields = []; IMP.fileName = ''; IMP.detected = null; IMP.done = false;
    IMP.clientErrors = []; IMP.badCells = new Set();
    impEl('imp-file').value = '';
    impEl('imp-file-report').innerHTML = '';
    impEl('imp-result').innerHTML = '';
    delete impEl('imp-result').dataset.keep;
    impEl('imp-preview').innerHTML = '';
    impEl('imp-preview-note').textContent = '';
    impToggle('imp-preview-title', false);
    impToggle('imp-preview-wrap', false);
    impEl('imp-drop-title').textContent = 'Drop a .csv file here or click to choose';
    impEl('imp-drop-sub').textContent = 'The file stays in your browser until you press Import.';
    impRefreshState();
}

// ------------------------------------------------------------------ manuscript tools

const IMP_TOOLS = { manuscript: null, tradition: null };

function impToolsRefresh() {
    const hasMs = !!IMP_TOOLS.manuscript;
    const hasTr = !!IMP_TOOLS.tradition;
    impEl('tools-export').disabled = !hasMs || !impEl('tools-export-table').value;
    impEl('tools-delete').disabled = !hasMs;
    impEl('tools-untradition').disabled = !hasTr;
    impEl('tools-assign').disabled = !(hasMs && hasTr);
    impEl('tools-assign-hint').textContent = hasMs && hasTr
        ? `Adds every formula used in “${IMP_TOOLS.manuscript.text}” to “${IMP_TOOLS.tradition.text}”.`
        : hasTr ? 'Choose the manuscript on the left to add its formulas.' : 'Choose a manuscript on the left and a tradition here.';
}

async function impToolAction(url, method, successText, failureLabel) {
    const out = impEl('tools-result');
    out.innerHTML = '<p class="imp-spinner">Working…</p>';
    try {
        const response = await fetch(url, { method, credentials: 'include', headers: { 'X-CSRFToken': impGetCookie('csrftoken') } });
        const text = await response.text();
        let data = null;
        try { data = JSON.parse(text); } catch (e) { /* e.g. an HTML 403 page */ }
        if (response.ok && data && data.status === 'success') {
            out.innerHTML = impNote('ok', impEscape(successText(data)));
            return;
        }
        let reason = (data && (data.message || data.info || data.detail)) || text.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 200);
        out.innerHTML = impNote('error', `${impEscape(failureLabel)} (HTTP ${response.status}${reason ? ': ' + impEscape(reason) : ''}).`);
    } catch (error) {
        out.innerHTML = impNote('error', `${impEscape(failureLabel)}: ${impEscape(error.message || 'network error')}.`);
    }
}

// ------------------------------------------------------------------ init

function impSelect2(selector, url, placeholder, onChange) {
    const $el = $(selector);
    $el.select2({
        ajax: { url: pageRoot + url, dataType: 'json', xhrFields: { withCredentials: true } },
        placeholder,
        allowClear: true,
        width: '100%',
    });
    $el.on('select2:select', (e) => onChange({ id: e.params.data.id, text: e.params.data.text }));
    $el.on('select2:clear', () => onChange(null));
}

window.importer_init = async function () {
    try {
        const response = await fetch(pageRoot + '/import/spec/', { credentials: 'include' });
        IMP.spec = await response.json();
    } catch (error) {
        impEl('imp-auth').textContent = 'Could not load the import definitions from the server. Reload the page.';
        impEl('imp-auth').classList.remove('imp-hidden');
        return;
    }
    IMP.spec.tables.forEach((table) => { IMP.tables[table.key] = table; });
    IMP.table = IMP.spec.tables[0].key;

    const option = (table) =>
        `<option value="${impEscape(table.key)}">${impEscape(table.label)}${table.writable_here ? '' : ' (eCatalogus only)'}</option>`;
    const perMs = IMP.spec.tables.filter((t) => t.needs_manuscript);
    const other = IMP.spec.tables.filter((t) => !t.needs_manuscript);
    impEl('imp-table').innerHTML = `<optgroup label="Data of one manuscript">${perMs.map(option).join('')}</optgroup>`
        + `<optgroup label="Catalogue and vocabularies">${other.map(option).join('')}</optgroup>`;
    impEl('tools-export-table').innerHTML = IMP.spec.tables.filter((t) => t.exportable)
        .map((t) => `<option value="${impEscape(t.key)}">${impEscape(t.label)}</option>`).join('');
    impEl('imp-table').addEventListener('change', (e) => {
        IMP.table = e.target.value;
        impRenderTableInfo();
        if (IMP.rows.length) { IMP.done = false; delete impEl('imp-result').dataset.keep; impValidate(); } else impRefreshState();
    });
    impRenderTableInfo();

    // file input & drop zone
    const drop = impEl('imp-drop');
    impEl('imp-file').addEventListener('change', (e) => impReadFile(e.target.files[0]));
    ['dragenter', 'dragover'].forEach((type) => drop.addEventListener(type, (e) => { e.preventDefault(); drop.classList.add('is-dragover'); }));
    ['dragleave', 'drop'].forEach((type) => drop.addEventListener(type, (e) => { e.preventDefault(); drop.classList.remove('is-dragover'); }));
    drop.addEventListener('drop', (e) => impReadFile(e.dataTransfer.files[0]));

    impSelect2('#imp-ms', '/manuscripts-autocomplete/', 'Search for a manuscript', (value) => {
        IMP.manuscript = value; delete impEl('imp-result').dataset.keep; impRefreshState();
    });
    impSelect2('#imp-contrib', '/contributors-autocomplete/', 'Search for a contributor', (value) => {
        IMP.contributor = value; delete impEl('imp-result').dataset.keep; impRefreshState();
    });
    impEl('imp-use-uuids').addEventListener('change', () => { delete impEl('imp-result').dataset.keep; impRefreshState(); });
    impEl('imp-ms-add').addEventListener('click', (e) => {
        e.preventDefault();
        const popup = window.open(pageRoot + '/admin/indexerapp/manuscripts/add/', 'add_manuscript', 'height=800,width=1200,resizable=yes,scrollbars=yes');
        if (popup) popup.focus();
    });

    impEl('imp-check').addEventListener('click', () => impSend(true));
    impEl('imp-run').addEventListener('click', () => impSend(false));
    impEl('imp-reset').addEventListener('click', impReset);

    // manuscript tools
    impSelect2('#tools-ms', '/manuscripts-autocomplete/', 'Search for a manuscript', (value) => { IMP_TOOLS.manuscript = value; impToolsRefresh(); });
    impSelect2('#tools-tradition', '/traditions-autocomplete/', 'Search for a tradition', (value) => { IMP_TOOLS.tradition = value; impToolsRefresh(); });
    impEl('tools-export-table').addEventListener('change', impToolsRefresh);
    impEl('tools-export').addEventListener('click', () => {
        const table = impEl('tools-export-table').value;
        window.location.href = pageRoot + `/export/table/${encodeURIComponent(table)}/by-uuid/${encodeURIComponent(IMP_TOOLS.manuscript.id)}/`;
    });
    impEl('tools-delete').addEventListener('click', () => {
        const name = IMP_TOOLS.manuscript.text;
        if (!confirm(`Delete ALL content of “${name}”?\n\nThis cannot be undone. Download the content as CSV first (table “Manuscript content”) if you may need it.`)) return;
        impToolAction(pageRoot + `/delete/content/by-uuid/${encodeURIComponent(IMP_TOOLS.manuscript.id)}/`, 'DELETE',
            (d) => `Deleted ${d.deleted_count} content rows of “${name}”.`, 'Could not delete the content');
    });
    impEl('tools-assign').addEventListener('click', () => {
        const { manuscript, tradition } = IMP_TOOLS;
        if (!confirm(`Add every formula used in “${manuscript.text}” to the tradition “${tradition.text}”?`)) return;
        impToolAction(pageRoot + `/assign-ms-content-to-tradition/by-uuid/${encodeURIComponent(manuscript.id)}/${encodeURIComponent(tradition.id)}/`, 'POST',
            (d) => `${d.added_count} formulas added to “${tradition.text}” (formulas already in it were left as they were).`, 'Could not assign the formulas');
    });
    impEl('tools-untradition').addEventListener('click', () => {
        const { tradition } = IMP_TOOLS;
        if (!confirm(`Remove ALL formulas from the tradition “${tradition.text}”?\n\nThe formulas themselves are kept; only their link to this tradition is removed.`)) return;
        impToolAction(pageRoot + `/delete/tradition-formulas/${encodeURIComponent(tradition.id)}/`, 'DELETE',
            (d) => `Removed ${d.deleted_count} formulas from “${tradition.text}”.`, 'Could not remove the formulas');
    });
    impToolsRefresh();

    // a file handed over by the catalogue parser
    let pending = null;
    try { pending = JSON.parse(sessionStorage.getItem(IMP_HANDOFF_KEY) || 'null'); sessionStorage.removeItem(IMP_HANDOFF_KEY); } catch (e) { pending = null; }
    if (pending && pending.csv) {
        impLoadCsv(pending.csv, pending.name || 'catalogue_parser.csv');
        document.getElementById('csv-import').scrollIntoView({ behavior: 'smooth' });
    }

    impRefreshState();
};
