"""Assigning ``digital_page_number`` from folio / page references.

Every per-manuscript table that has a "where in MS" column (``where_in_ms_from``)
also has ``digital_page_number``: the 1-based index of the image in the digital
copy (IIIF canvas, gallery image, PDF page). The viewer links need that number,
because folio labels such as ``7v`` rarely match the labels of the digital copy
(the Yale manifest of US-NHub 883 has empty canvas labels, BSB uses ``7v (0018)``).

The editor gives one or more *anchors* ("folio 7v is digital page 24"). Every
reference is turned into a linear position (``1r`` = 1, ``1v`` = 2, ``2r`` = 3, …
for foliation; the page number for pagination) and shifted by the offset of the
nearest anchor at or before it, so a single anchor covers a regular scan and every
further anchor absorbs one irregularity (an inserted colour chart, a missing leaf).
References that cannot be parsed (``Ir``, ``plat_supérieur``) only get a number from
an anchor with exactly the same label.

Writes go through ``QuerySet.update`` on purpose: the ``pre_save`` signal in
:mod:`indexerapp.signals` would otherwise replace the computed number on Layouts,
Quires, Decoration … with the one copied from Content. ``entry_date`` is bumped by
hand so the ETL delta export still picks the rows up.
"""

import re

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from .models import (
    Calendar,
    Content,
    Decoration,
    Layouts,
    ManuscriptHands,
    ManuscriptMusicNotations,
    Quires,
)


#: Tables offered by the tool, in display order: key -> (model, label).
TABLES = {
    'content': (Content, 'Content'),
    'decoration': (Decoration, 'Decoration'),
    'layouts': (Layouts, 'Layouts'),
    'quires': (Quires, 'Quires'),
    'music_notation': (ManuscriptMusicNotations, 'Music notation'),
    'hands': (ManuscriptHands, 'Hands'),
    'calendar': (Calendar, 'Calendar'),
}

MODE_FOLIATION = 'foliation'
MODE_PAGINATION = 'pagination'

_PREFIX = r'(?:(?:fol|fo|ff|f|pp|p|s)\.?\s*)?'
_FOLIO_RE = re.compile(r'^' + _PREFIX + r'(\d+)\s*([rv])\b', re.IGNORECASE)
# The CSV importer once stored 7r / 7v as 7.1 / 7.2.
_FOLIO_DECIMAL_RE = re.compile(r'^' + _PREFIX + r'(\d+)\.([12])$')
_NUMBER_RE = re.compile(r'^' + _PREFIX + r'(\d+)\b')


def normalize_label(label):
    return re.sub(r'\s+', '', str(label or '')).lower()


def detect_mode(foliation_or_pagination, labels):
    """``foliation`` or ``pagination`` for a manuscript.

    The manuscript field wins; without it, any ``r``/``v`` reference means foliation.
    """
    value = (foliation_or_pagination or '').strip().upper()
    if value.startswith('FOLI'):
        return MODE_FOLIATION
    if value.startswith('PAGIN'):
        return MODE_PAGINATION
    for label in labels:
        if label and (_FOLIO_RE.match(str(label).strip()) or _FOLIO_DECIMAL_RE.match(str(label).strip())):
            return MODE_FOLIATION
    return MODE_PAGINATION


def label_position(label, mode):
    """Linear position of a folio/page reference, or ``None`` when it cannot be parsed.

    Foliation: ``1r`` = 1, ``1v`` = 2, ``7v`` = 14, ``8r`` = 15; a bare number is a recto
    (quires are described by their first leaf). Pagination: the page number.
    """
    text = str(label or '').strip()
    if not text or text == '-':
        return None
    if mode == MODE_FOLIATION:
        match = _FOLIO_RE.match(text)
        if match:
            folio, side = int(match.group(1)), match.group(2).lower()
            return 2 * folio - (1 if side == 'r' else 0) if folio > 0 else None
        match = _FOLIO_DECIMAL_RE.match(text)
        if match:
            folio, side = int(match.group(1)), match.group(2)
            return 2 * folio - (1 if side == '1' else 0) if folio > 0 else None
        match = _NUMBER_RE.match(text)
        if match and not re.match(r'^' + _PREFIX + r'\d+\s*[a-z]', text, re.IGNORECASE):
            folio = int(match.group(1))
            return 2 * folio - 1 if folio > 0 else None
        return None
    match = _NUMBER_RE.match(text)
    if match:
        page = int(match.group(1))
        return page if page > 0 else None
    return None


class AnchorError(ValueError):
    pass


def build_mapper(anchors, mode):
    """Return ``mapper(label) -> (dpn or None, rule)`` built from the editor's anchors."""
    exact = {}
    positional = []
    for anchor in anchors or []:
        label = str(anchor.get('where') or '').strip()
        try:
            dpn = int(anchor.get('dpn'))
        except (TypeError, ValueError):
            raise AnchorError(f'Anchor "{label}": digital page must be a whole number.')
        if not label:
            raise AnchorError('Every anchor needs a folio / page reference.')
        if dpn < 1:
            raise AnchorError(f'Anchor "{label}": digital page must be 1 or more.')
        key = normalize_label(label)
        if key in exact and exact[key] != dpn:
            raise AnchorError(f'Anchor "{label}" is given twice with different digital pages.')
        exact[key] = dpn
        position = label_position(label, mode)
        if position is not None:
            positional.append((position, dpn, label))

    positional.sort()
    for (pos_a, dpn_a, label_a), (pos_b, dpn_b, label_b) in zip(positional, positional[1:]):
        if pos_a == pos_b and dpn_a != dpn_b:
            raise AnchorError(f'Anchors "{label_a}" and "{label_b}" point at the same leaf with different pages.')
        if dpn_b <= dpn_a and pos_b > pos_a:
            raise AnchorError(
                f'Anchor "{label_b}" (page {dpn_b}) comes after "{label_a}" (page {dpn_a}) in the manuscript, '
                'so its digital page must be higher.'
            )

    def mapper(label):
        key = normalize_label(label)
        if key and key in exact:
            return exact[key], 'anchor'
        position = label_position(label, mode)
        if position is None or not positional:
            return None, 'unparsed' if position is None else 'no_anchor'
        base = positional[0]
        for candidate in positional:
            if candidate[0] <= position:
                base = candidate
            else:
                break
        return position + (base[1] - base[0]), f'offset from {base[2]}'

    return mapper


#: Fields that say what a non-Content row is about, shown next to its page in the preview.
_DESCRIPTION_FIELDS = {
    'decoration': ('decoration_type_uuid', 'decoration_subtype_uuid', 'location_on_the_page', 'ornamented_text'),
    'layouts': ('name', 'how_many_columns', 'lines_per_page_minimum', 'lines_per_page_maximum'),
    'quires': ('sequence_of_the_quire', 'type_of_the_quire'),
    'music_notation': ('music_notation_name_uuid', 'comment'),
    'hands': ('hand_name_in_ms', 'hand_uuid', 'script_name_uuid'),
    'calendar': ('month', 'day', 'latin_name', 'feast_name'),
}


def _row_description(table_key, obj):
    parts = []
    if table_key == 'content':
        if obj.rubric_name_from_ms:
            parts.append(obj.rubric_name_from_ms)
        text = obj.formula_text or (obj.formula_uuid.text if obj.formula_uuid_id and obj.formula_uuid else '')
        if text:
            parts.append(text)
        return ' | '.join(parts)[:220]
    for name in _DESCRIPTION_FIELDS.get(table_key, ()):
        try:
            value = getattr(obj, name, None)
        except Exception:  # dangling uuid FK
            value = None
        if value not in (None, ''):
            parts.append(f'{name.replace("_uuid", "").replace("_", " ")}: {value}')
    return ' | '.join(parts)[:220]


def manuscript_rows(manuscript, table_keys=None):
    """All rows of the selected tables that belong to ``manuscript``."""
    rows = []
    for key, (model, label) in TABLES.items():
        if table_keys is not None and key not in table_keys:
            continue
        queryset = model.objects.filter(manuscript_uuid=manuscript)
        if key == 'content':
            queryset = queryset.select_related('formula_uuid').order_by('sequence_in_ms', 'id')
        else:
            queryset = queryset.order_by('id')
        for obj in queryset:
            rows.append({
                'table': key,
                'table_label': label,
                'uuid': str(obj.uuid) if obj.uuid else None,
                'id': obj.pk,
                'sequence': getattr(obj, 'sequence_in_ms', None),
                'where_from': obj.where_in_ms_from or '',
                'where_to': obj.where_in_ms_to or '',
                'dpn': obj.digital_page_number,
                'description': _row_description(key, obj),
            })
    return rows


def simulate(manuscript, anchors, mode, tables, overwrite=False, max_dpn=None):
    """Compute the new ``digital_page_number`` for every row; nothing is written.

    Row statuses: ``new`` (empty -> value), ``same``, ``change`` (value -> other value,
    written only with ``overwrite``), ``keep`` (would change, but overwrite is off),
    ``unmapped`` (reference not understood, no exact anchor), ``out_of_range``
    (below 1 or above ``max_dpn``), ``empty`` (no reference at all).
    """
    mapper = build_mapper(anchors, mode)
    rows = manuscript_rows(manuscript, tables)
    summary = {}
    for row in rows:
        new, rule = (None, 'empty') if not row['where_from'] else mapper(row['where_from'])
        old = row['dpn']
        if not row['where_from']:
            status = 'empty'
        elif new is None:
            status = 'unmapped'
        elif new < 1 or (max_dpn and new > max_dpn):
            status = 'out_of_range'
        elif old is None:
            status = 'new'
        elif old == new:
            status = 'same'
        else:
            status = 'change' if overwrite else 'keep'
        row.update(new_dpn=new, rule=rule, status=status, write=status in ('new', 'change'))
        table_summary = summary.setdefault(row['table'], {'label': row['table_label'], 'total': 0})
        table_summary['total'] += 1
        table_summary[status] = table_summary.get(status, 0) + 1
    return rows, summary


def apply(manuscript, anchors, mode, tables, overwrite=False, max_dpn=None):
    """Write the simulated values; returns ``(rows, summary, previous)``.

    ``previous`` lists the old value of every written row, so the change can be undone
    with :func:`restore`.
    """
    rows, summary = simulate(manuscript, anchors, mode, tables, overwrite=overwrite, max_dpn=max_dpn)
    now = timezone.now()
    previous = []
    with transaction.atomic():
        for row in rows:
            if not row['write']:
                continue
            model = TABLES[row['table']][0]
            model.objects.filter(pk=row['id'], manuscript_uuid=manuscript).update(
                digital_page_number=row['new_dpn'], entry_date=now
            )
            previous.append({'table': row['table'], 'id': row['id'], 'uuid': row['uuid'],
                             'where_from': row['where_from'], 'dpn': row['dpn'], 'new_dpn': row['new_dpn']})
    return rows, summary, previous


def restore(manuscript, previous):
    """Put back the values saved by :func:`apply` (only rows still holding the applied value)."""
    now = timezone.now()
    restored = skipped = 0
    with transaction.atomic():
        for item in previous or []:
            entry = TABLES.get(item.get('table'))
            if not entry:
                skipped += 1
                continue
            old = item.get('dpn')
            old = int(old) if old not in (None, '') else None
            updated = entry[0].objects.filter(
                pk=item.get('id'), manuscript_uuid=manuscript, digital_page_number=item.get('new_dpn')
            ).update(digital_page_number=old, entry_date=now)
            restored += updated
            skipped += 1 - updated
    return restored, skipped


def manuscripts_overview(manuscripts):
    """Per manuscript: rows with a reference and rows that already have a digital page."""
    stats = {}
    for key, (model, _label) in TABLES.items():
        aggregated = (
            model.objects.filter(manuscript_uuid__isnull=False)
            .values('manuscript_uuid')
            .annotate(
                total=Count('id'),
                with_where=Count('id', filter=~Q(where_in_ms_from='') & Q(where_in_ms_from__isnull=False)),
                with_dpn=Count('digital_page_number'),
            )
        )
        for item in aggregated:
            entry = stats.setdefault(str(item['manuscript_uuid']), {})
            entry[key] = {'total': item['total'], 'with_where': item['with_where'], 'with_dpn': item['with_dpn']}

    result = []
    for ms in manuscripts:
        tables = stats.get(str(ms.uuid), {})
        if not tables:
            continue
        with_where = sum(t['with_where'] for t in tables.values())
        with_dpn = sum(t['with_dpn'] for t in tables.values())
        result.append({
            'uuid': str(ms.uuid),
            'id': ms.pk,
            'name': ms.name,
            'rism_id': ms.rism_id,
            'foliation_or_pagination': ms.foliation_or_pagination,
            'viewer': viewer_type(ms),
            'tables': tables,
            'with_where': with_where,
            'with_dpn': with_dpn,
            'missing': max(with_where - with_dpn, 0),
        })
    return result


def viewer_type(ms):
    if ms.iiif_manifest_url and ms.iiif_manifest_url != '-':
        return 'iiif'
    if ms.pdf_url and ms.pdf_url != '-':
        return 'pdf'
    if ms.images.exists():
        return 'gallery'
    if ms.image:
        return 'image'
    return 'none'
