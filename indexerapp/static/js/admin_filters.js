// Inputs of the admin sidebar filters (indexerapp/admin_filters.py).
// Each filter body lists its query parameters; Apply / Enter / a select2 change
// writes them into the URL (dropping the page number) and reloads the list.
(function () {
    'use strict';

    function apply(body) {
        const url = new URL(window.location.href);
        url.searchParams.delete('p');
        body.querySelectorAll('[data-param]').forEach((input) => {
            let value;
            if (input.tagName === 'SELECT') {
                value = Array.from(input.selectedOptions).map((o) => o.value).join(',');
            } else {
                value = input.value.trim();
            }
            if (value) url.searchParams.set(input.dataset.param, value);
            else url.searchParams.delete(input.dataset.param);
        });
        window.location.href = url.toString();
    }

    function init() {
        const params = new URLSearchParams(window.location.search);
        document.querySelectorAll('[data-lp-filter]').forEach((body) => {
            body.querySelectorAll('input[data-param]').forEach((input) => {
                input.value = params.get(input.dataset.param) || '';
                input.addEventListener('keydown', (e) => {
                    if (e.key === 'Enter') { e.preventDefault(); apply(body); }
                });
            });
            const button = body.querySelector('.lp-apply');
            if (button) button.addEventListener('click', () => apply(body));

            const select = body.querySelector('select[data-param]');
            const $ = window.django && window.django.jQuery;
            if (select && $ && $.fn.select2) {
                $(select).select2({
                    width: '100%',
                    placeholder: 'Search…',
                    allowClear: true,
                    minimumInputLength: 0,
                    ajax: {
                        url: select.dataset.url,
                        dataType: 'json',
                        delay: 250,
                        data: (p) => ({ term: p.term || '', page: p.page || 1 }),
                    },
                });
                $(select).on('change', () => apply(body));
            }
        });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
