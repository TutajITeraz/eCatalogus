"""Data consistency check: the same name written in several ways.

Backend of the "Data consistency" tool (``/static/page.html?p=data_consistency``,
view :class:`indexerapp.views.DataConsistencyView`) and of the management command
``python manage.py check_data_consistency``.

``find_groups`` reads the distinct values of one or more text columns of a table and
groups the values that are the same after normalisation (letter case, spaces,
optionally accents and punctuation) or that differ by at most ``max_distance``
edits (Levenshtein distance). Nothing is written.

``apply_groups`` repairs the groups an editor confirmed, in one transaction:

* ``values`` mode rewrites the column of every row that holds a variant to the
  chosen spelling (for free-text columns such as ``indexerapp_clla.liturgical_genre``);
* ``records`` mode merges dictionary rows: every foreign key, many-to-many link and
  attribute debate that points to a duplicate is moved to the kept row, then the
  duplicate is deleted (the delete is recorded for the ETL sync like any other).

Rows that are changed get a new ``entry_date`` so the ETL delta export picks them up.
"""

from __future__ import annotations

import string
import unicodedata
from collections import defaultdict

from django.apps import apps
from rapidfuzz.distance import Levenshtein
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from etlapp.model_categories import MODEL_CATEGORIES

APP_LABEL = 'indexerapp'
MAX_DISTANCE = 3
MAX_DISTINCT_VALUES = 40000
KEY_SEPARATOR = ' | '

# Checks offered first in the tool, with the recommended mode.
PRESETS = [
    {'model': 'Clla', 'fields': ['liturgical_genre'], 'mode': 'values',
     'label': 'CLLA - liturgical genre (free text)'},
    {'model': 'Clla', 'fields': ['provenance'], 'mode': 'values',
     'label': 'CLLA - provenance (free text)'},
    {'model': 'Places', 'fields': ['city_today_local_language', 'repository_today_local_language'], 'mode': 'records',
     'label': 'Places - city + repository'},
    {'model': 'Places', 'fields': ['city_today_local_language'], 'mode': 'values',
     'label': 'Places - city (local language)'},
    {'model': 'RiteNames', 'fields': ['name'], 'mode': 'records', 'label': 'Rite names'},
    {'model': 'ContentFunctions', 'fields': ['name'], 'mode': 'records', 'label': 'Content functions'},
    {'model': 'LiturgicalGenres', 'fields': ['title'], 'mode': 'records', 'label': 'Liturgical genres'},
    {'model': 'ScriptNames', 'fields': ['name'], 'mode': 'records', 'label': 'Script names'},
    {'model': 'TimeReference', 'fields': ['time_description'], 'mode': 'records', 'label': 'Time references (dating)'},
    {'model': 'Bibliography', 'fields': ['title'], 'mode': 'records', 'label': 'Bibliography titles'},
    {'model': 'Formulas', 'fields': ['text'], 'mode': 'records', 'label': 'Formulas (texts)'},
]


class ConsistencyError(ValueError):
    """A request the tool cannot run (unknown table or column, bad parameters)."""


# --------------------------------------------------------------------------- introspection

def _text_fields(model):
    return [
        field for field in model._meta.concrete_fields
        if isinstance(field, (models.CharField, models.TextField))
        and not field.choices
        and field.name not in ('uuid',)
    ]


def _incoming_relations(model):
    """Foreign keys and many-to-many links of other tables that point to ``model``."""
    relations = []
    for rel in model._meta.related_objects:
        if rel.many_to_many:
            through = rel.through
            for field in through._meta.concrete_fields:
                if isinstance(field, models.ForeignKey) and field.related_model is model:
                    relations.append((through, field))
        elif isinstance(rel.field, models.ForeignKey):
            relations.append((rel.related_model, rel.field))
    return relations


def _forward_m2m_fields(model):
    return [field for field in model._meta.many_to_many]


def checkable_models():
    """Tables the tool may check: catalogue tables (not local ones such as AI queries)."""
    result = []
    for model in apps.get_app_config(APP_LABEL).get_models():
        category = MODEL_CATEGORIES.get(model.__name__)
        if category in (None, 'local'):
            continue
        fields = _text_fields(model)
        if not fields:
            continue
        has_uuid = any(f.name == 'uuid' for f in model._meta.concrete_fields)
        result.append({
            'model': model.__name__,
            'table': model._meta.db_table,
            'verbose_name': str(model._meta.verbose_name_plural),
            'category': category,
            'fields': [{'name': f.name, 'label': str(f.verbose_name)} for f in fields],
            'references': len(_incoming_relations(model)),
            'can_merge_records': has_uuid,
        })
    result.sort(key=lambda item: item['model'].lower())
    return result


def get_model(model_name):
    try:
        model = apps.get_model(APP_LABEL, model_name)
    except LookupError as exc:
        raise ConsistencyError(f'Unknown table: {model_name}') from exc
    if MODEL_CATEGORIES.get(model.__name__) in (None, 'local'):
        raise ConsistencyError(f'Table {model_name} cannot be checked')
    return model


def get_fields(model, field_names):
    allowed = {f.name: f for f in _text_fields(model)}
    if not field_names:
        raise ConsistencyError('Choose at least one column')
    fields = []
    for name in field_names:
        if name not in allowed:
            raise ConsistencyError(f'{model.__name__}.{name} is not a text column that can be checked')
        if name not in [f.name for f in fields]:
            fields.append(allowed[name])
    return fields


# --------------------------------------------------------------------------- normalisation

_PUNCT_TABLE = str.maketrans({ch: ' ' for ch in string.punctuation + '–—‘’“”'})


def normalize(text, *, ignore_case=True, ignore_accents=False, ignore_punctuation=False):
    value = '' if text is None else str(text)
    if ignore_punctuation:
        value = value.translate(_PUNCT_TABLE)
    if ignore_accents:
        value = ''.join(ch for ch in unicodedata.normalize('NFKD', value) if not unicodedata.combining(ch))
    value = ' '.join(value.split())
    if ignore_case:
        value = value.casefold()
    return value


def _row_key(row, field_names):
    parts = [row.get(name) for name in field_names]
    if all(part in (None, '') for part in parts):
        return None
    return KEY_SEPARATOR.join('' if part is None else str(part) for part in parts)


# --------------------------------------------------------------------------- grouping

class _UnionFind:
    def __init__(self, size):
        self.parent = list(range(size))

    def find(self, item):
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _fuzzy_pairs(texts, max_distance, min_length):
    """Pairs (i, j, distance) of ``texts`` within ``max_distance`` edits (C speed, by length window)."""
    if max_distance <= 0 or len(texts) < 2:
        return []
    import numpy as np
    from rapidfuzz.process import cdist

    order = sorted((i for i, t in enumerate(texts) if len(t) >= min_length), key=lambda i: len(texts[i]))
    lengths = [len(texts[i]) for i in order]
    pairs = []
    chunk = 400
    start = 0
    while start < len(order):
        stop = min(start + chunk, len(order))
        rows = order[start:stop]
        # candidates: strings at most max_distance longer than the longest in this chunk
        hi = stop
        limit = lengths[stop - 1] + max_distance
        while hi < len(order) and lengths[hi] <= limit:
            hi += 1
        cols = order[start:hi]
        matrix = cdist(
            [texts[i] for i in rows], [texts[j] for j in cols],
            scorer=Levenshtein.distance, score_cutoff=max_distance, workers=-1,
        )
        for r, c in np.argwhere(matrix <= max_distance):
            if c <= r:  # cols starts at the same offset as rows: skip self and mirrored pairs
                continue
            pairs.append((rows[r], cols[c], int(matrix[r][c])))
        start = stop
    return pairs


def find_groups(model_name, field_names, *, mode='values', max_distance=0, ignore_case=True,
                ignore_accents=False, ignore_punctuation=False, min_length=4, max_groups=500):
    """Groups of values of ``model_name.field_names`` that look like spellings of one name.

    Each group lists its variants (raw text, number of rows, normalised text) and, when the
    table has a ``uuid``, its records with the number of references to each, so the editor
    can pick the spelling or the record to keep.
    """
    model = get_model(model_name)
    fields = get_fields(model, field_names)
    names = [f.name for f in fields]
    try:
        max_distance = max(0, min(int(max_distance or 0), MAX_DISTANCE))
        min_length = max(1, int(min_length or 1))
        max_groups = max(1, int(max_groups or 500))
    except (TypeError, ValueError) as exc:
        raise ConsistencyError('Distance, minimum length and group limit must be numbers') from exc

    has_uuid = any(f.name == 'uuid' for f in model._meta.concrete_fields)
    value_fields = ['pk'] + (['uuid'] if has_uuid else []) + names
    variants = {}  # raw key -> {'rows': [...]}
    for row in model.objects.values(*value_fields).iterator(chunk_size=5000):
        key = _row_key(row, names)
        if key is None:
            continue
        variants.setdefault(key, []).append(row)
    if len(variants) > MAX_DISTINCT_VALUES:
        raise ConsistencyError(
            f'{len(variants)} different values: too many to compare (limit {MAX_DISTINCT_VALUES}).'
        )

    raw_keys = list(variants)
    normalized = [normalize(k, ignore_case=ignore_case, ignore_accents=ignore_accents,
                            ignore_punctuation=ignore_punctuation) for k in raw_keys]

    # identical after normalisation
    by_norm = defaultdict(list)
    for index, norm in enumerate(normalized):
        by_norm[norm].append(index)
    norm_texts = list(by_norm)
    uf = _UnionFind(len(norm_texts))
    distances = {}
    for i, j, distance in _fuzzy_pairs(norm_texts, max_distance, min_length):
        uf.union(i, j)
        distances[(min(i, j), max(i, j))] = distance

    components = defaultdict(list)
    for index in range(len(norm_texts)):
        components[uf.find(index)].append(index)

    references_cache = {}
    relations = _incoming_relations(model) if has_uuid else []
    groups = []
    for members in components.values():
        raw_indexes = [raw for norm_index in members for raw in by_norm[norm_texts[norm_index]]]
        # a group needs two spellings, or (records mode) two records with the same spelling
        record_count = sum(len(variants[raw_keys[i]]) for i in raw_indexes)
        if len(raw_indexes) < 2 and not (mode == 'records' and has_uuid and record_count > 1):
            continue
        max_pair = max((distances.get((min(a, b), max(a, b)), 0) for a in members for b in members if a < b), default=0)
        group_variants = []
        for raw_index in raw_indexes:
            key = raw_keys[raw_index]
            rows = variants[key]
            entry = {'value': key, 'normalized': normalized[raw_index], 'rows': len(rows)}
            if has_uuid:
                entry['records'] = [
                    {'pk': row['pk'], 'uuid': str(row['uuid']) if row['uuid'] else None,
                     'references': _reference_count(model, relations, row, references_cache)}
                    for row in rows
                ]
            group_variants.append(entry)
        group_variants.sort(key=lambda v: (-v['rows'], v['value']))
        reference = group_variants[0]['normalized']
        for variant in group_variants:
            variant['distance'] = Levenshtein.distance(reference, variant['normalized'])
        groups.append({
            'kind': 'spelling' if len(raw_indexes) > 1 else 'duplicate records',
            'distance': max_pair,
            'rows': record_count,
            'variants': group_variants,
        })

    groups.sort(key=lambda g: (-len(g['variants']), -g['rows'], g['variants'][0]['value'].casefold()))
    truncated = len(groups) > max_groups
    return {
        'model': model.__name__,
        'table': model._meta.db_table,
        'fields': names,
        'mode': mode,
        'category': MODEL_CATEGORIES.get(model.__name__),
        'can_merge_records': has_uuid,
        'distinct_values': len(raw_keys),
        'group_count': len(groups),
        'truncated': truncated,
        'groups': groups[:max_groups],
    }


def _reference_count(model, relations, row, cache):
    instance_values = cache.get(row['pk'])
    if instance_values is None:
        instance_values = model.objects.filter(pk=row['pk']).values(*{f.target_field.attname for _m, f in relations}).first() or {}
        cache[row['pk']] = instance_values
    total = 0
    for related_model, field in relations:
        value = instance_values.get(field.target_field.attname)
        if value is None:
            continue
        total += related_model._default_manager.filter(**{field.attname: value}).count()
    return total


# --------------------------------------------------------------------------- repair

def _touch_kwargs(model):
    return {'entry_date': timezone.now()} if any(f.name == 'entry_date' for f in model._meta.concrete_fields) else {}


def _rewrite_values(model, field, canonical, variants):
    """Set ``field`` to ``canonical`` on every row holding one of ``variants`` (exact, case-sensitive)."""
    changed = 0
    to_change = [v for v in variants if v != canonical]
    if not to_change:
        return 0
    pks = [
        row['pk'] for row in model.objects.filter(**{f'{field.name}__in': to_change}).values('pk', field.name)
        # MySQL "=" ignores case on *_ci columns: keep only rows that really differ
        if row[field.name] in to_change
    ]
    if pks:
        changed = model.objects.filter(pk__in=pks).update(**{field.name: canonical}, **_touch_kwargs(model))
    return changed


def _merge_records(model, keep, duplicates):
    """Point every reference of ``duplicates`` to ``keep`` and delete the duplicates."""
    report = {'moved': defaultdict(int), 'dropped_duplicate_links': defaultdict(int), 'deleted': 0}
    relations = _incoming_relations(model)
    content_type = ContentType.objects.get_for_model(model)
    attribute_debate = apps.get_model(APP_LABEL, 'AttributeDebate')

    for duplicate in duplicates:
        for related_model, field in relations:
            old_value = getattr(duplicate, field.target_field.attname)
            new_value = getattr(keep, field.target_field.attname)
            if old_value is None or old_value == new_value:
                continue
            label = f'{related_model._meta.db_table}.{field.column}'
            queryset = related_model._default_manager.filter(**{field.attname: old_value})
            if not queryset.exists():
                continue
            try:
                with transaction.atomic():
                    report['moved'][label] += queryset.update(**{field.attname: new_value}, **_touch_kwargs(related_model))
            except IntegrityError:
                # a link table already holds the same link to the kept row: move row by row and
                # drop the links that would be duplicates
                for row in list(queryset):
                    try:
                        with transaction.atomic():
                            related_model._default_manager.filter(pk=row.pk).update(
                                **{field.attname: new_value}, **_touch_kwargs(related_model))
                            report['moved'][label] += 1
                    except IntegrityError:
                        row.delete()
                        report['dropped_duplicate_links'][label] += 1

        if getattr(duplicate, 'uuid', None) and getattr(keep, 'uuid', None):
            moved = attribute_debate.objects.filter(content_type=content_type, object_uuid=duplicate.uuid).update(
                object_uuid=keep.uuid)
            if moved:
                report['moved']['attribute_debate.object_uuid'] += moved

        for m2m in _forward_m2m_fields(model):
            linked = list(getattr(duplicate, m2m.name).all())
            if linked:
                getattr(keep, m2m.name).add(*linked)
                report['moved'][f'{m2m.m2m_db_table()}'] += len(linked)

        duplicate.delete()
        report['deleted'] += 1

    return report


def apply_groups(model_name, field_names, mode, groups):
    """Repair the confirmed ``groups``; all or nothing.

    ``values`` mode: each group is ``{"keep": "<spelling>", "variants": ["<spelling>", ...]}``
    (one column only). ``records`` mode: each group is ``{"keep": <pk>, "merge": [<pk>, ...]}``.
    """
    model = get_model(model_name)
    fields = get_fields(model, field_names)
    if mode not in ('values', 'records'):
        raise ConsistencyError('mode must be "values" or "records"')
    if not groups:
        raise ConsistencyError('Select at least one group')

    summary = {'mode': mode, 'model': model.__name__, 'groups': 0, 'rows_changed': 0,
               'records_deleted': 0, 'moved': defaultdict(int), 'dropped_duplicate_links': defaultdict(int)}

    with transaction.atomic():
        if mode == 'values':
            if len(fields) != 1:
                raise ConsistencyError('Rewriting values works on one column at a time')
            field = fields[0]
            for group in groups:
                keep = group.get('keep')
                variants = [v for v in (group.get('variants') or []) if isinstance(v, str)]
                if not isinstance(keep, str) or not keep.strip() or not variants:
                    raise ConsistencyError('Each group needs the spelling to keep and its variants')
                summary['rows_changed'] += _rewrite_values(model, field, keep, variants)
                summary['groups'] += 1
        else:
            if not any(f.name == 'uuid' for f in model._meta.concrete_fields):
                raise ConsistencyError(f'{model.__name__} has no uuid: its records cannot be merged')
            for group in groups:
                try:
                    keep_pk = int(group.get('keep'))
                    merge_pks = sorted({int(pk) for pk in (group.get('merge') or [])} - {keep_pk})
                except (TypeError, ValueError) as exc:
                    raise ConsistencyError('Record ids must be numbers') from exc
                if not merge_pks:
                    raise ConsistencyError('Each group needs at least one record to merge into the kept one')
                keep = model.objects.filter(pk=keep_pk).first()
                duplicates = list(model.objects.filter(pk__in=merge_pks))
                if keep is None or len(duplicates) != len(merge_pks):
                    raise ConsistencyError('A selected record no longer exists: run the check again')
                report = _merge_records(model, keep, duplicates)
                summary['records_deleted'] += report['deleted']
                for label, count in report['moved'].items():
                    summary['moved'][label] += count
                for label, count in report['dropped_duplicate_links'].items():
                    summary['dropped_duplicate_links'][label] += count
                summary['groups'] += 1

    summary['moved'] = dict(summary['moved'])
    summary['dropped_duplicate_links'] = dict(summary['dropped_duplicate_links'])
    return summary
