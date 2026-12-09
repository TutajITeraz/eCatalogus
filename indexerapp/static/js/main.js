var user="";

let pageRoot, projectId, foreign_id_name;

const defaultUiVisibility = {
    menu: {
        about: true,
        manuscripts: true,
        contentAnalysis: true,
        aiTools: true,
        aiHands: true,
    },
    // Manuscripts list: map toggle and the fields of the table rows
    manuscriptTable: {
        mapView: true,
        placeOfOrigin: true,
        medievalProvenance: true,
        folios: true,
        measurements: true,
        mainScript: true,
        decorated: true,
        musicNotation: true,
        bindingDate: true,
    },
    manuscriptFilters: {
        mainInfo: true,
        // Main Info rows
        foreignId: true,
        liturgicalGenre: true,
        shelfmark: true,
        placeOfOrigin: true,
        provenance: true,
        provenanceCountries: true,
        formOfItem: true,
        decorated: true,
        musicNotation: true,
        // Opt-in: the original eCLLA filters (enabled in static_eclla/js/config.js)
        repositoryCity: false,
        clla: false,
        // Quick filters next to the view toggle
        quickDecoration: true,
        quickMusicNotation: true,
        // Tabs
        codicology: true,
        paleography: true,
        layout: true,
        binding: true,
        condition: true,
        content: true,
        musicology: true,
        decoration: true,
        bibliography: true,
    },
    manuscriptSort: {
        bindingDate: true,
        rismId: true,
    },
    manuscriptSections: {
        mainInfo: true,
        clla: true,
        codicology: true,
        watermarks: true,
        quires: true,
        layouts: true,
        scripts: true,
        mainHands: true,
        additionHands: true,
        musicNotation: true,
        binding: true,
        decoration: true,
        initials: true,
        miniatures: true,
        bordersOthers: true,
        condition: true,
        content: true,
        history: true,
        originsDating: true,
        provenanceHistory: true,
        bibliography: true,
    },
};

const defaultSiteFeatures = {
    sourceProject: false,
    sourceProjectFilter: false,
    // Anonymous visitors are sent to the login page everywhere except "about".
    // Public catalogues (eCLLA) switch this off in their static_<instance>/js/config.js.
    requireLogin: true,
};

function mergeNestedBooleans(defaults, overrides) {
    const merged = {};
    const source = overrides || {};

    Object.keys(defaults).forEach(function (groupKey) {
        merged[groupKey] = { ...defaults[groupKey] };
        const overrideGroup = source[groupKey] || {};
        Object.keys(overrideGroup).forEach(function (key) {
            merged[groupKey][key] = overrideGroup[key] !== false;
        });
    });

    return merged;
}

if (window.SITE_CONFIG) {
    // Config provided by instance overlay (static_mpl/js/config.js or static_ecatalogus/js/config.js)
    pageRoot        = window.SITE_CONFIG.pageRoot;
    projectId       = window.SITE_CONFIG.projectId;
    foreign_id_name = window.SITE_CONFIG.foreign_id_name || 'foreign id';
} else {
    // Fallback: no config.js overlay present — derive from current URL.
    // Note: window.location.origin preserves the port (unlike hostname alone).
    const origin = window.location.origin;

    pageRoot        = origin;
    projectId       = 0;
    foreign_id_name = 'Manuscripta.pl';

    if (origin === "https://eclla.hostline.net.pl") {
        pageRoot  = "https://monumenta-poloniae-liturgica.ispan.pl";
        projectId = 1; // eCLLA
    } else if (origin === "https://monumenta-poloniae-liturgica.ispan.pl"
            || origin === "https://lp.hostline.net.pl"
            || origin === "http://lp.hostline.net.pl"
            || origin === "https://liturgicapoloniae.hostline.net.pl"
            || origin === "http://liturgicapoloniae.hostline.net.pl") {
        pageRoot  = "https://monumenta-poloniae-liturgica.ispan.pl";
        projectId = 2; // LP
    }

    if (projectId === 0)
        foreign_id_name = 'foreign id';
    else if (projectId === 1)
        foreign_id_name = 'CLLA no.';
}


window.pageRoot = pageRoot;
window.projectId= projectId;
window.foreign_id_name = foreign_id_name;
window.siteUiVisibility = mergeNestedBooleans(defaultUiVisibility, window.SITE_CONFIG && window.SITE_CONFIG.uiVisibility);
window.siteFeatures = {
    ...defaultSiteFeatures,
    ...((window.SITE_CONFIG && window.SITE_CONFIG.features) || {}),
};

window.isUiVisible = function (scope, key) {
    const group = window.siteUiVisibility[scope] || {};
    return group[key] !== false;
};

window.isFeatureEnabled = function (key) {
    return window.siteFeatures[key] === true;
};

window.applyConfiguredVisibility = function (root = document) {
    const elements = [];

    if (root.matches && (root.matches('[data-ui-scope][data-ui-key]') || root.matches('[data-ui-feature]'))) {
        elements.push(root);
    }

    if (root.querySelectorAll) {
        root.querySelectorAll('[data-ui-scope][data-ui-key], [data-ui-feature]').forEach(function (element) {
            elements.push(element);
        });
    }

    elements.forEach(function (element) {
        let isVisible = true;
        const featureKey = element.dataset.uiFeature;

        if (featureKey) {
            isVisible = window.isFeatureEnabled(featureKey);
        } else {
            isVisible = window.isUiVisible(element.dataset.uiScope, element.dataset.uiKey);
        }

        element.hidden = !isVisible;
        element.style.display = isVisible ? '' : 'none';
    });
};

function startConfiguredVisibilityObserver() {
    const observer = new MutationObserver(function (mutations) {
        mutations.forEach(function (mutation) {
            mutation.addedNodes.forEach(function (node) {
                if (node.nodeType === Node.ELEMENT_NODE) {
                    window.applyConfiguredVisibility(node);
                }
            });
        });
    });

    observer.observe(document.body, { childList: true, subtree: true });
    window.applyConfiguredVisibility(document);
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', startConfiguredVisibilityObserver, { once: true });
} else {
    startConfiguredVisibilityObserver();
}

window.getManuscriptPageUrl = function (manuscript) {
    if (manuscript && manuscript.uuid) {
        return '/static/page.html?p=manuscript&manuscript_uuid=' + encodeURIComponent(manuscript.uuid);
    }

    return '/static/page.html?p=manuscript';
};

window.isUuidLike = function (value) {
    return typeof value === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value);
};

window.getManuscriptSelectorValue = function (manuscript) {
    if (!manuscript) {
        return null;
    }

    if (typeof manuscript === 'string') {
        return window.isUuidLike(manuscript) ? manuscript : null;
    }

    return manuscript.uuid || null;
};

window.getSelectedManuscriptSelector = function (selector) {
    const element = $(selector);
    if (!element.length) {
        return null;
    }

    if (element.hasClass('select2-hidden-accessible')) {
        const selection = element.select2('data')[0];
        return window.getManuscriptSelectorValue(selection);
    }

    return window.getManuscriptSelectorValue(element.val());
};

window.getManuscriptSelectorQuery = function (manuscript) {
    const selector = window.getManuscriptSelectorValue(manuscript);
    if (!selector) {
        return '';
    }

    return 'manuscript_uuid=' + encodeURIComponent(selector);
};

window.addManuscriptSelectorParam = function (payload, manuscript) {
    const selector = window.getManuscriptSelectorValue(manuscript);
    if (!selector) {
        return payload;
    }

    payload.manuscript_uuid = selector;
    return payload;
};

window.appendManuscriptSelectorToFormData = function (formData, manuscript) {
    const selector = window.getManuscriptSelectorValue(manuscript);
    if (!selector) {
        return formData;
    }

    formData.append('manuscript_uuid', selector);
    return formData;
};

const queryString = window.location.search;
const urlParams = new URLSearchParams(queryString);

var page = urlParams.get('p');

if(!page)
    page = "about";

function loadPageScript(pageName) {
    if (pageName !== 'manuscript') {
        return;
    }

    const scriptId = `page-script-${pageName}`;
    if (document.getElementById(scriptId)) {
        return;
    }

    const script = document.createElement('script');
    script.id = scriptId;
    script.src = `${pageRoot}/static/js/${pageName}.js?v=20261208`;
    script.async = false;
    document.head.appendChild(script);
}

loadPageScript(page);

let main_info_lock = false; // Flag to check if the request is in progress
let main_info = null; // Cached data

let fetchOnceData = {};
let fetchOnceLocks = {};

async function fetchOnce(url) {
  while (fetchOnceLocks[url]) {
    // Wait until the lock is released
    await new Promise(resolve => setTimeout(resolve, 100));
  }

  if (!fetchOnceData[url] && !fetchOnceLocks[url]) {
    // Set the lock to prevent multiple requests for the same URL
    fetchOnceLocks[url] = true;

    try {
      // Use AJAX to fetch data from the specified URL
      const response = await fetch(url, {
        credentials: 'include'
      });
      if (!response.ok) {
        throw new Error(`fetchOnce failed: ${response.status} ${response.statusText}`);
      }
      fetchOnceData[url] = await response.json();
      if (url.startsWith(pageRoot + "/main_info/")) {
        DISPLAY_EDIT_OPTIONS = Boolean(fetchOnceData[url]?.edit_mode);
      }
    } finally {
      // Release the lock
      fetchOnceLocks[url] = false;
    }
  }

  return fetchOnceData[url];
}

function start() {
    var user="Unknown user";

    return {
        page: '...loading...',
        fetch(file) {
            fetch(file).then((result) => result.text())
            .then((page) => {
                this.page = page;
            })
        }
    }
}

async function getMainInfo() {
    return fetchOnce(pageRoot+`/main_info/`);
  }

async function getUsername()
{
    const main_info = await getMainInfo();
    const user = main_info.username

    if( user == "" && page !='about' && window.isFeatureEnabled('requireLogin'))
	    //alert('no user');
        window.location.href = pageRoot + "/static/login.html";

    return user;
}

getUsername();


async function canUserImport()
{
    const main_info = await getMainInfo();
    return main_info.import_permissions;
}

async function canUserVisitAdmin()
{
    const main_info = await getMainInfo();
    return main_info.is_staff;
}


///////////////////////////////////////////////////////////////////////////////////////


function foliationPagination(value)
{
    if (value == null)
        return '';
    return value.replace('.0','').replace('.1','r').replace('.2','v');
}

function renderImg( data, type, row, meta ) {
    if(!data) return 'no preview';
        else return '<img style="max-width:150px" src="'+pageRoot+'/media/'+data+'"></img>';
}

function removeZeros(value)
{
    if (value == null)
        return '';
    return value.replace('.00','');
}

const fieldPrefixes = {

}

const fieldSuffixes = {
    'page_size_max_height': ' mm',
    'page_size_max_width': ' mm',
    'paper_size_max_height': ' mm',
    'paper_size_max_width': ' mm',
    'parchment_thickness': ' mm',
}

const fieldProcessors = {
    'where_in_ms_from': foliationPagination,
    'where_in_ms_to': foliationPagination,
    'page_size_max_height': removeZeros,
    'page_size_max_width': removeZeros,
    'paper_size_max_height': removeZeros,
    'paper_size_max_width': removeZeros,
    'parchment_thickness': removeZeros,
}

const displayNames = {
    'foreign_id': foreign_id_name,    //W PL będzie "MSPL no."
    'rism_id': "RISM",
    'doi': "DOI",
    'shelf_mark': "shelfmark"
}

function getPrintableValues(fname, fvalue) {
    if(!fname)
        return {name:'',value:''};

    if(fvalue == null)
        fvalue = '-'

    if(fvalue == "None")
        fvalue = '-'

    if(fvalue === true)
        fvalue = 'yes'

    if(fvalue === false)
        fvalue = 'no'


    value_prefix = fieldPrefixes[fname]||'';
    value_suffix = fieldSuffixes[fname]||'';

    procFunc = fieldProcessors[fname];
    if(procFunc)
        fvalue = procFunc(fvalue)

    //fname = fname.replace('_',' ')
    name_changed = displayNames[fname]
    if(name_changed)
        fname = name_changed;
    else    
        fname = fname.split('_').join(' ');

    return {
        name: fname,
        value: value_prefix+ fvalue + value_suffix,
    }
}
function isUnsureFlag(value) {
    return value === true || value === 'Yes' || value === 'yes';
}

function renderUnsurePlace(placeText, row) {
    if (!row || !isUnsureFlag(row.unsure))
        return placeText;
    return (placeText == null ? '' : placeText) + ' <a class="unsure-marker" title="unsure">(?)</a>';
}

function getPrintableValueFromDict(dict,fname)
{
    if(dict === 'undefined' || dict === null )
        return '';

    fvalue = dict[fname] || '';
    if(fvalue == '')
        return '';
    const {name, value} = getPrintableValues(fname, fvalue);
    return value;
}

window.addEventListener('DOMContentLoaded', event => {

    // Toggle the side navigation
    const sidebarToggle = document.body.querySelector('#sidebarToggle');
    if (sidebarToggle) {
        // Uncomment Below to persist sidebar toggle between refreshes
        // if (localStorage.getItem('sb|sidebar-toggle') === 'true') {
        //     document.body.classList.toggle('sb-sidenav-toggled');
        // }
        sidebarToggle.addEventListener('click', event => {
            event.preventDefault();
            document.body.classList.toggle('sb-sidenav-toggled');
            localStorage.setItem('sb|sidebar-toggle', document.body.classList.contains('sb-sidenav-toggled'));
        });
    }

});

function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            // Instances name the CSRF cookie '<instance>_csrftoken', so 'csrftoken' matches either form.
            var eq = cookie.indexOf('=');
            var cookieName = cookie.substring(0, eq);
            if (cookieName === name || (name === 'csrftoken' && cookieName.endsWith('_csrftoken'))) {
                cookieValue = decodeURIComponent(cookie.substring(eq + 1));
                break;
            }
        }
    }
    return cookieValue;
}


var DISPLAY_EDIT_OPTIONS = null;

// ---------------------------------------------------------------------------
// "where in MS" links
//
// A folio label (7v) rarely matches the label of the digital copy, so the links
// navigate by `digital_page_number` (1-based index of the IIIF canvas, gallery
// image or PDF page) whenever the row has one, and fall back to label matching.
// `where_in_ms_to` has no page number of its own: it is derived from the
// distance between the two references (7v -> 8r is one page further).
// On pages without a viewer the link opens the manuscript page at that page.
// ---------------------------------------------------------------------------

const WHERE_IN_MS_PREFIX = '(?:(?:fol|fo|ff|f|pp|p|s)\\.?\\s*)?';

function whereInMsMode(labels) {
    const declared = (window.whereInMsDefaultMode || '').toLowerCase();
    if (declared.startsWith('foli')) return 'foliation';
    if (declared.startsWith('pagin')) return 'pagination';
    const folio = new RegExp('^' + WHERE_IN_MS_PREFIX + '\\d+\\s*[rv]\\b', 'i');
    return (labels || []).some(l => l && folio.test(String(l).trim())) ? 'foliation' : 'pagination';
}

// Linear position of a reference: foliation 1r=1, 1v=2, 2r=3 …; pagination = page number.
function whereInMsPosition(label, mode) {
    if (label == null) return null;
    const text = String(label).trim();
    if (!text || text === '-') return null;
    let m;
    if (mode === 'foliation') {
        m = text.match(new RegExp('^' + WHERE_IN_MS_PREFIX + '(\\d+)\\s*([rv])\\b', 'i'));
        if (m) return 2 * parseInt(m[1], 10) - (m[2].toLowerCase() === 'r' ? 1 : 0);
        m = text.match(new RegExp('^' + WHERE_IN_MS_PREFIX + '(\\d+)\\.([12])$'));
        if (m) return 2 * parseInt(m[1], 10) - (m[2] === '1' ? 1 : 0);
        m = text.match(new RegExp('^' + WHERE_IN_MS_PREFIX + '(\\d+)$'));
        if (m) return 2 * parseInt(m[1], 10) - 1;
        return null;
    }
    m = text.match(new RegExp('^' + WHERE_IN_MS_PREFIX + '(\\d+)$'));
    return m ? parseInt(m[1], 10) : null;
}

function _whereInMsEscape(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, ch => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[ch]));
}

// HTML of the "where in MS" cell: one link for a single page, "from - to" for a range.
function whereInMsLinks(row, manuscriptUuid) {
    const from = row.where_in_ms_from;
    const to = row.where_in_ms_to;
    const dpn = parseInt(row.digital_page_number, 10);
    const ms = manuscriptUuid || row.manuscript_uuid || row.manuscript || '';
    const link = label =>
        `<b><a class="where-in-ms-link" style="cursor:pointer" data-label="${_whereInMsEscape(label)}"` +
        ` data-from="${_whereInMsEscape(from)}" data-dpn="${dpn > 0 ? dpn : ''}" data-ms="${_whereInMsEscape(ms)}"` +
        ` title="${dpn > 0 ? 'digital page ' + dpn : 'no digital page number'}"` +
        ` onclick="goToWhereInMs(this)">${_whereInMsEscape(label)}</a></b>`;
    const hasFrom = from != null && from !== '' && from !== '-';
    const hasTo = to != null && to !== '' && to !== '-' && to !== 'None';
    if (!hasFrom && !hasTo) return '';
    if (!hasTo || to === from) return link(from);
    if (!hasFrom) return link(to);
    return link(from) + ' - ' + link(to);
}

// Digital page of `label`, given the row's digital page for `from`.
function whereInMsTargetPage(label, from, dpn) {
    dpn = parseInt(dpn, 10);
    if (!(dpn > 0)) return null;
    if (label === from) return dpn;
    const mode = whereInMsMode([from, label]);
    const a = whereInMsPosition(from, mode);
    const b = whereInMsPosition(label, mode);
    if (a == null || b == null) return null;
    const target = dpn + (b - a);
    return target > 0 ? target : null;
}

function goToWhereInMs(el) {
    const label = el.dataset.label;
    const target = whereInMsTargetPage(label, el.dataset.from, el.dataset.dpn);
    if (typeof window.goToDigitalPage === 'function') {
        if (target && window.goToDigitalPage(target)) return;
        if (typeof window.goToCanvasByLabel === 'function') window.goToCanvasByLabel(label);
        return;
    }
    if (!el.dataset.ms) return;
    const params = new URLSearchParams({ p: 'manuscript', manuscript_uuid: el.dataset.ms, folio: label });
    if (target) params.set('dpn', target);
    window.open(`${pageRoot}/static/page.html?${params.toString()}`, '_blank');
}
