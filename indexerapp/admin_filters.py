"""Sidebar filters for the Django admin change lists.

Every filter is built by a small factory that returns a :class:`ListFilter`
subclass, so a ``list_filter`` reads like a description of the table::

    list_filter = [
        id_filter(),
        lookup_filter('dating_uuid', TimeReference, 'Dating'),
        range_filter('how_many_quires', 'Number of quires'),
        dating_filter('dating_uuid', 'Dating (century)'),
        presence_filter('Digitised', Q(iiif_manifest_url__gt='') | Q(pdf_url__gt='')),
    ]

Kinds of filters:

* :func:`lookup_filter` - entries of a vocabulary, chosen in a select2 box with
  search (several at once; a row matches when it is linked to any of them),
* :func:`range_filter`, :func:`dating_filter`, :func:`count_filter` - min / max,
* :func:`id_filter` - a list of ids and id ranges, e.g. ``12, 40-45``,
* :func:`text_filter` - "contains", case-insensitive,
* :func:`bool_filter`, :func:`choice_filter`, :func:`presence_filter` - links.

Every filter narrows the queryset with ``pk__in=<subquery>``: conditions that
cross a reverse relation (``ms_hands__...``) then never duplicate rows, and
each filter is evaluated on its own, as on the public manuscripts page.

The query-string parameters are prefixed with ``f_`` and contain no ``__``, so
the admin's ``lookup_allowed`` check (which runs before the filters take their
parameters) lets them through.
"""

from __future__ import annotations

import re
import uuid as uuid_lib

from django.apps import apps
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.db import models
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.urls import reverse

LOOKUP_PAGE_SIZE = 30
FILTER_TEMPLATE = 'admin/indexerapp/filters/widget.html'


def _slug(text):
    return re.sub(r'[^a-z0-9]+', '_', str(text).lower()).strip('_')


def _last(value):
    if isinstance(value, (list, tuple)):
        return value[-1] if value else ''
    return value


class _BaseFilter(admin.ListFilter):
    """A filter driven by named query parameters (``f_<slug>`` + optional suffixes)."""

    template = FILTER_TEMPLATE
    widget = ''
    slug = ''
    suffixes = ('',)

    def __init__(self, request, params, model, model_admin):
        super().__init__(request, params, model, model_admin)
        self.model = model
        self.model_admin = model_admin
        self.values = {}
        for name in self.expected_parameters():
            if name in params:
                value = _last(params.pop(name))
                self.used_parameters[name] = value
                self.values[name] = str(value).strip()

    def param(self, suffix=''):
        return f'f_{self.slug}{suffix}'

    def value(self, suffix=''):
        return self.values.get(self.param(suffix), '')

    def expected_parameters(self):
        return [self.param(suffix) for suffix in self.suffixes]

    def has_output(self):
        return True

    def is_active(self):
        return any(self.values.values())

    def condition(self):
        """A ``Q`` on the admin's model, or ``None`` when the filter is not active."""
        raise NotImplementedError

    def queryset(self, request, queryset):
        try:
            condition = self.condition()
        except (ValueError, TypeError):
            condition = None
        if condition is None:
            return queryset
        return queryset.filter(pk__in=self.model._default_manager.filter(condition).values('pk'))

    def choices(self, changelist):
        # Only the "clear" link: the inputs are rendered by the template from ``spec``.
        yield {
            'selected': not self.is_active(),
            'query_string': changelist.get_query_string(remove=self.expected_parameters()),
            'display': 'All',
        }

    @property
    def param_names(self):
        return ' '.join(self.expected_parameters())


# --------------------------------------------------------------------------- inputs

class _RangeFilter(_BaseFilter):
    widget = 'range'
    suffixes = ('_min', '_max')
    path = ''
    lower_path = None      # row value compared with "max" (defaults to ``path``)
    upper_path = None      # row value compared with "min" (defaults to ``path``)
    step = '1'
    number = float

    def _number(self, suffix):
        text = self.value(suffix).replace(',', '.')
        return self.number(text) if text else None

    def condition(self):
        low, high = self._number('_min'), self._number('_max')
        if low is None and high is None:
            return None
        q = Q()
        if low is not None:
            q &= Q(**{f'{self.upper_path or self.path}__gte': low})
        if high is not None:
            q &= Q(**{f'{self.lower_path or self.path}__lte': high})
        return q


class _CountFilter(_RangeFilter):
    relation = ''
    count_filter = None

    def condition(self):
        low, high = self._number('_min'), self._number('_max')
        if low is None and high is None:
            return None
        counted = self.model._default_manager.annotate(
            _n=Count(self.relation, filter=self.count_filter, distinct=True))
        if low is not None:
            counted = counted.filter(_n__gte=low)
        if high is not None:
            counted = counted.filter(_n__lte=high)
        return Q(pk__in=counted.values('pk'))


ID_PART_RE = re.compile(r'^\s*(\d+)\s*(?:-\s*(\d+))?\s*$')


class _IdFilter(_BaseFilter):
    widget = 'text'
    placeholder = 'e.g. 12, 40-45'
    path = 'id'

    def condition(self):
        text = self.value()
        if not text:
            return None
        q = Q()
        matched = False
        normalised = re.sub(r'\s*-\s*', '-', text)
        for piece in re.split(r'[,;\s]+', normalised):
            match = ID_PART_RE.match(piece)
            if not match:
                continue
            matched = True
            first, last = int(match[1]), match[2]
            if last is None:
                q |= Q(**{self.path: first})
            else:
                low, high = sorted((first, int(last)))
                q |= Q(**{f'{self.path}__gte': low, f'{self.path}__lte': high})
        return q if matched else Q(pk__in=[])


class _TextFilter(_BaseFilter):
    widget = 'text'
    placeholder = 'contains…'
    paths = ()

    def condition(self):
        text = self.value()
        if not text:
            return None
        q = Q()
        for path in self.paths:
            q |= Q(**{f'{path}__icontains': text})
        return q


class _LookupFilter(_BaseFilter):
    """Select2 multi-select over a vocabulary (values are UUIDs, or pks for models without one)."""

    widget = 'lookup'
    path = ''
    target = None

    @property
    def key_field(self):
        return 'uuid' if any(f.name == 'uuid' for f in self.target._meta.concrete_fields) else 'pk'

    def selected_keys(self):
        keys = []
        for part in self.value().split(','):
            part = part.strip()
            if not part:
                continue
            if self.key_field == 'uuid':
                try:
                    keys.append(uuid_lib.UUID(part))
                except ValueError:
                    continue
            elif part.isdigit():
                keys.append(int(part))
        return keys

    def condition(self):
        if not self.value():
            return None
        return Q(**{f'{self.path}__{self.key_field}__in': self.selected_keys()})

    def selected_options(self):
        keys = self.selected_keys()
        if not keys:
            return []
        objects = self.target._default_manager.filter(**{f'{self.key_field}__in': keys})
        return [{'id': str(getattr(obj, self.key_field)), 'text': str(obj)} for obj in objects]

    @property
    def lookup_url(self):
        opts = self.target._meta
        return reverse('admin-filter-lookup', kwargs={'app_label': opts.app_label, 'model_name': opts.model_name})


# --------------------------------------------------------------------------- links

class _LinksFilter(_BaseFilter):
    widget = 'links'
    options = ()            # (value, label, Q)

    def condition(self):
        for value, _label, q in self.options:
            if self.value() == value:
                return q
        return None

    def choices(self, changelist):
        current = self.value()
        yield {
            'selected': not current,
            'query_string': changelist.get_query_string(remove=self.expected_parameters()),
            'display': 'All',
        }
        for value, label, _q in self.options:
            yield {
                'selected': current == value,
                'query_string': changelist.get_query_string({self.param(): value}),
                'display': label,
            }


# --------------------------------------------------------------------------- factories

def _make(base, title, slug=None, **attrs):
    attrs = {'title': title, 'slug': slug or _slug(title), **attrs}
    return type(f'{base.__name__}_{attrs["slug"]}', (base,), attrs)


def lookup_filter(path, target, title=None, slug=None):
    """Rows linked (through ``path``, a relation) to any of the chosen ``target`` entries."""
    title = title or target._meta.verbose_name.capitalize()
    return _make(_LookupFilter, title, slug or _slug(path), path=path, target=target)


def range_filter(path, title, slug=None, lower_path=None, upper_path=None, step='1', integer=True):
    """``min <= value <= max``; with ``lower_path`` / ``upper_path`` the row's span must overlap [min, max]."""
    return _make(_RangeFilter, title, slug or _slug(path), path=path, lower_path=lower_path,
                 upper_path=upper_path, step=step, number=int if integer else float)


def dating_filter(path, title='Dating (century)', slug=None, years=False):
    """A dating (``TimeReference``) that overlaps the given centuries or years."""
    unit = 'year' if years else 'century'
    return range_filter(f'{path}__{unit}_from', title, slug or _slug(f'{path}_{unit}'),
                        lower_path=f'{path}__{unit}_from', upper_path=f'{path}__{unit}_to')


def dating_filters(path, label):
    return [dating_filter(path, f'{label} (century)'), dating_filter(path, f'{label} (year)', years=True)]


def count_filter(relation, title, slug=None, condition=None):
    """Number of related rows (``relation``, optionally only those matching ``condition``) within [min, max]."""
    return _make(_CountFilter, title, slug or _slug(f'n_{relation}'), relation=relation, count_filter=condition)


def id_filter(path='id', title='ID', slug=None):
    return _make(_IdFilter, title, slug or _slug(path), path=path)


def text_filter(paths, title, slug=None):
    paths = (paths,) if isinstance(paths, str) else tuple(paths)
    return _make(_TextFilter, title, slug or _slug(paths[0]), paths=paths)


def bool_filter(path, title, slug=None):
    """Yes / No / Unknown for a boolean field (through relations as well)."""
    return _make(_LinksFilter, title, slug or _slug(path), options=(
        ('yes', 'Yes', Q(**{path: True})),
        ('no', 'No', Q(**{path: False})),
        ('unknown', 'Unknown', Q(**{f'{path}__isnull': True})),
    ))


def choice_filter(path, title, choices, slug=None):
    """One of a field's ``choices``."""
    return _make(_LinksFilter, title, slug or _slug(path), options=tuple(
        (str(value), str(label), Q(**{path: value})) for value, label in choices
    ) + (('none', '(empty)', Q(**{f'{path}__isnull': True}) | Q(**{path: ''})),))


def presence_filter(title, condition, slug=None, yes='Yes', no='No'):
    """Rows matching ``condition`` (Yes) or not matching it (No)."""
    return _make(_LinksFilter, title, slug, options=(
        ('yes', yes, condition),
        ('no', no, ~condition),
    ))


def has_related_filter(relation, title, slug=None):
    """Whether the row has at least one ``relation`` row."""
    return presence_filter(title, Q(**{f'{relation}__isnull': False}), slug=slug or _slug(f'has_{relation}'))


def field_filters(model, fields, prefix='', label=''):
    """Sensible filters for ``fields`` of ``model`` (reached through ``prefix`` from the admin's model).

    A relation gets a select2 box, a number a min / max range, a boolean
    Yes / No, a field with choices its list of values.
    """
    filters = []
    for name in fields:
        field = model._meta.get_field(name)
        path = f'{prefix}{name}'
        title = (label + ': ' if label else '') + str(field.verbose_name).replace('_', ' ')
        if name.endswith('_uuid') and field.many_to_one:
            title = title[:-5] if title.endswith(' uuid') else title
            filters.append(lookup_filter(path, field.related_model, title.capitalize()))
        elif field.choices:
            filters.append(choice_filter(path, title.capitalize(), field.choices))
        elif isinstance(field, models.BooleanField):
            filters.append(bool_filter(path, title.capitalize()))
        elif isinstance(field, (models.IntegerField, models.DecimalField, models.FloatField)):
            integer = isinstance(field, models.IntegerField)
            filters.append(range_filter(path, title.capitalize(), integer=integer, step='1' if integer else 'any'))
        elif isinstance(field, models.DateTimeField) or isinstance(field, models.DateField):
            filters.append((path, admin.DateFieldListFilter))
        else:
            raise ValueError(f'no automatic filter for {model.__name__}.{name}')
    return filters


class FilterMediaMixin:
    """Loads select2 and the small script behind the filter inputs on the change list."""

    class Media:
        css = {'all': ('admin/css/vendor/select2/select2.css', 'css/admin_filters.css')}
        js = (
            'admin/js/vendor/jquery/jquery.js',
            'admin/js/vendor/select2/select2.full.js',
            'admin/js/jquery.init.js',
            'js/admin_filters.js',
        )


# --------------------------------------------------------------------------- select2 data

def _search_fields(model):
    model_admin = admin.site._registry.get(model)
    if model_admin is not None and getattr(model_admin, 'search_fields', None):
        return model_admin, None
    char_fields = [f.name for f in model._meta.concrete_fields if isinstance(f, (models.CharField, models.TextField))]
    return None, char_fields


@staff_member_required
def lookup_view(request, app_label, model_name):
    """``/admin/filter-lookup/<app>/<model>/?term=&page=`` - select2 data for :func:`lookup_filter`."""
    try:
        model = apps.get_model(app_label, model_name)
    except LookupError:
        raise Http404('Unknown model')
    if not request.user.has_perm(f'{app_label}.view_{model._meta.model_name}') and \
            not request.user.has_perm(f'{app_label}.change_{model._meta.model_name}'):
        raise PermissionDenied

    term = (request.GET.get('term') or request.GET.get('q') or '').strip()
    try:
        page = max(1, int(request.GET.get('page') or 1))
    except ValueError:
        page = 1

    queryset = model._default_manager.all()
    if term:
        model_admin, char_fields = _search_fields(model)
        if model_admin is not None:
            queryset, _duplicates = model_admin.get_search_results(request, queryset, term)
            queryset = queryset.distinct()
        else:
            q = Q()
            for name in char_fields:
                q |= Q(**{f'{name}__icontains': term})
            if term.isdigit():
                q |= Q(pk=int(term))
            queryset = queryset.filter(q)

    ordering = model._meta.ordering or ['pk']
    queryset = queryset.order_by(*ordering)
    start = (page - 1) * LOOKUP_PAGE_SIZE
    chunk = list(queryset[start:start + LOOKUP_PAGE_SIZE + 1])
    key_field = 'uuid' if any(f.name == 'uuid' for f in model._meta.concrete_fields) else 'pk'
    return JsonResponse({
        'results': [{'id': str(getattr(obj, key_field)), 'text': str(obj)} for obj in chunk[:LOOKUP_PAGE_SIZE]],
        'pagination': {'more': len(chunk) > LOOKUP_PAGE_SIZE},
    })
