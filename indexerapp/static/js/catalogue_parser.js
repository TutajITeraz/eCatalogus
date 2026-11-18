// Catalogue parser (/static/page.html?p=catalogue_parser).
// Turns "Rubric (f. 12v); Next rubric (f. 13r-14v)" into rows of the Content
// import format. The column list comes from /import/spec/ so the file always
// matches the importer.

const CP = {
    headers: null,
    rows: [],
    // Columns the parser fills; shown in the preview.
    previewColumns: ['sequence_in_ms', 'where_in_ms_from', 'where_in_ms_to', 'digital_page_number', 'rubric_name_from_ms', 'rubric_sequence_in_the_MS'],
};

const CP_FALLBACK_HEADERS = CP.previewColumns.concat(['formula_id', 'formula_text_from_ms', 'function_id', 'comments']);
const CP_EXAMPLE = 'Ordo ad faciendum catechumenum (f. 1r); Benedictio salis (f. 2v); Benedictio aquae (f. 3r-4v); '
    + 'Oratio super infantem (f. 4v); Ordo baptismi (f. 6r)';

function cpEscape(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

// "12v" -> {n: 12, side: 'v'}, "34" -> {n: 34, side: ''}
function cpParseLocation(text) {
    const match = /^(\d+)\s*([rv]?)$/i.exec(text.trim());
    return match ? { n: parseInt(match[1], 10), side: match[2].toLowerCase() } : null;
}

// Position of a leaf side / page in reading order (1r=1, 1v=2, 2r=3 ...; pages as they are).
function cpOrdinal(loc, foliation) {
    if (!foliation) return loc.n;
    return (loc.n - 1) * 2 + (loc.side === 'v' ? 2 : 1);
}

function cpLabel(ordinal, foliation) {
    if (!foliation) return String(ordinal);
    return `${Math.ceil(ordinal / 2)}${ordinal % 2 === 1 ? 'r' : 'v'}`;
}

function cpParse() {
    const text = document.getElementById('cp-text').value;
    const items = text.split(/[;\n]/).map((item) => item.trim()).filter(Boolean);
    const parsed = [];
    const unreadable = [];
    let foliation = null;

    items.forEach((item) => {
        const match = /^(.*?)\s*\(\s*(?:(f|ff|fol|p|pp|s)\.?\s*)?([0-9]+\s*[rv]?)(?:\s*[-–]\s*([0-9]+\s*[rv]?))?\s*\)\s*$/i.exec(item);
        if (!match || !match[1]) { unreadable.push(item); return; }
        const prefix = (match[2] || '').toLowerCase();
        const from = cpParseLocation(match[3]);
        const to = match[4] ? cpParseLocation(match[4]) : null;
        if (prefix.startsWith('f') || from.side) foliation = foliation ?? true;
        else if (prefix === 'p' || prefix === 'pp' || prefix === 's') foliation = foliation ?? false;
        parsed.push({ text: match[1].replace(/[\s,.:]+$/, ''), from, to });
    });

    foliation = foliation ?? false;
    const fmt = (loc) => (loc ? `${loc.n}${foliation ? loc.side : ''}` : '');
    const addDpn = document.getElementById('cp-dpn').checked;
    const addEmpty = document.getElementById('cp-empty-pages').checked;

    const rows = parsed.map((item, index) => ({
        sequence_in_ms: index + 1,
        rubric_sequence_in_the_MS: index + 1,
        rubric_name_from_ms: item.text,
        where_in_ms_from: fmt(item.from),
        where_in_ms_to: fmt(item.to),
        digital_page_number: addDpn ? cpOrdinal(item.from, foliation) : '',
        _ord: cpOrdinal(item.from, foliation),
    }));

    if (addEmpty && rows.length) {
        const used = new Set(rows.map((row) => row._ord));
        const max = Math.max(...rows.map((row) => row._ord));
        for (let ord = 1; ord <= max; ord += 1) {
            if (used.has(ord)) continue;
            rows.push({
                sequence_in_ms: '', rubric_sequence_in_the_MS: '', rubric_name_from_ms: '',
                where_in_ms_from: cpLabel(ord, foliation), where_in_ms_to: '',
                digital_page_number: addDpn ? ord : '', _ord: ord,
            });
        }
        rows.sort((a, b) => a._ord - b._ord || (a.sequence_in_ms || 0) - (b.sequence_in_ms || 0));
    }

    const unordered = rows.some((row, i) => i > 0 && row.sequence_in_ms && rows[i - 1].sequence_in_ms && row._ord < rows[i - 1]._ord);
    CP.rows = rows;
    return { parsed: parsed.length, unreadable, foliation, unordered, empty: rows.length - parsed.length };
}

function cpRender() {
    const result = cpParse();
    const report = [];
    if (!CP.rows.length && !result.unreadable.length) {
        report.push('<p class="imp-muted">Nothing parsed yet.</p>');
    } else {
        report.push(`<div class="imp-note ok"><b>${result.parsed} item${result.parsed === 1 ? '' : 's'}</b> read, numbered as
            <b>${result.foliation ? 'folios (1r, 1v …)' : 'pages'}</b>${result.empty ? `, plus ${result.empty} empty rows` : ''}.</div>`);
    }
    if (result.unordered) {
        report.push('<div class="imp-note warn">Some items are listed out of folio order - check that the locations are right.</div>');
    }
    if (result.unreadable.length) {
        report.push(`<div class="imp-note warn"><b>${result.unreadable.length} part${result.unreadable.length === 1 ? '' : 's'} could not be read</b>
            (no location in brackets at the end) and ${result.unreadable.length === 1 ? 'is' : 'are'} left out:
            <ul>${result.unreadable.slice(0, 30).map((u) => `<li>${cpEscape(u)}</li>`).join('')}</ul></div>`);
    }
    document.getElementById('cp-report').innerHTML = report.join('');

    const head = `<thead><tr>${CP.previewColumns.map((c) => `<th>${cpEscape(c)}</th>`).join('')}</tr></thead>`;
    const body = CP.rows.map((row) => `<tr>${CP.previewColumns.map((c) => `<td>${cpEscape(row[c])}</td>`).join('')}</tr>`).join('');
    document.getElementById('cp-table').innerHTML = CP.rows.length ? head + `<tbody>${body}</tbody>` : '';

    document.getElementById('cp-table-wrap').classList.toggle('imp-hidden', !CP.rows.length);
    document.getElementById('cp-download').disabled = !CP.rows.length;
    document.getElementById('cp-to-importer').disabled = !CP.rows.length;
}

function cpCsv() {
    const headers = CP.headers || CP_FALLBACK_HEADERS;
    const data = CP.rows.map((row) => headers.map((h) => (row[h] === undefined ? '' : row[h])));
    return Papa.unparse({ fields: headers, data });
}

window.catalogue_parser_init = async function () {
    try {
        const response = await fetch(pageRoot + '/import/spec/', { credentials: 'include' });
        const spec = await response.json();
        const content = spec.tables.find((table) => table.key === 'Content');
        CP.headers = content.columns.map((col) => col.name).filter((name) => name !== 'uuid');
    } catch (error) {
        CP.headers = null; // the fallback columns are still importable
    }

    let timer = null;
    const text = document.getElementById('cp-text');
    text.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(cpRender, 250); });
    ['cp-empty-pages', 'cp-dpn'].forEach((id) => document.getElementById(id).addEventListener('change', cpRender));
    document.getElementById('cp-example').addEventListener('click', () => { text.value = CP_EXAMPLE; cpRender(); });
    document.getElementById('cp-clear').addEventListener('click', () => { text.value = ''; cpRender(); });

    document.getElementById('cp-download').addEventListener('click', () => {
        const blob = new Blob([cpCsv()], { type: 'text/csv;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = 'catalogue_content.csv';
        link.click();
        URL.revokeObjectURL(url);
    });
    document.getElementById('cp-to-importer').addEventListener('click', () => {
        try {
            sessionStorage.setItem('importer_pending_csv', JSON.stringify({ csv: cpCsv(), name: 'catalogue_content.csv' }));
        } catch (error) {
            alert('The browser refused to pass the data on - use "Download .csv" and upload the file instead.');
            return;
        }
        window.location.href = '/static/page.html?p=importer#csv-import';
    });

    cpRender();
};
