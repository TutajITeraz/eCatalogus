import base64
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
import tomllib
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from django.apps import apps
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError, RestrictedError
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from indexerapp.models import DeletedRecord, Manuscripts
from ecatalogus.instance_settings import build_registry_peer_token_map, infer_instance_slug

from .main_guard import main_master_label, main_master_url, main_writes_allowed
from .model_categories import (
    SYNC_CATEGORIES,
    get_category_model_names,
    get_model_category,
    get_sync_model_names,
    summarize_categories,
)


IMPORT_LOGGER = logging.getLogger('etlapp.import')

# Relay hops a cascading refresh may travel. eCatalogus -> mpl -> limbo needs
# one; the cap is what keeps a mutually-parented pair of instances from looping.
UPSTREAM_REFRESH_MAX_DEPTH = 5

ETL_IMPORT_PERMISSION_NAMES = [
    'add_manuscripts',
    'add_content',
    'add_bibliography',
    'add_editioncontent',
    'add_formulas',
    'add_ritenames',
    'add_timereference',
]


class ETLRemoteRequestError(ValueError):
    """A peer answered with an HTTP error.

    Subclasses ValueError so every existing `except ValueError` around the ETL
    fetch keeps working, while callers that care can look at `status_code` —
    a 404 means the peer does not know the endpoint (an older instance), which
    is not the same failure as a peer that cannot be reached at all.
    """

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class ETLImportConflictError(Exception):
    def __init__(self, message, conflict=None, extra_payload=None):
        super().__init__(message)
        self.conflict = conflict
        self.extra_payload = extra_payload or {}

    def to_payload(self):
        payload = {'detail': str(self)}
        if self.conflict is not None:
            payload['conflict'] = self.conflict
        payload.update(self.extra_payload)
        return payload


def build_status_payload():
    peers = get_etl_peer_configs()
    slave_urls = [peer['url'] for peer in peers]
    role = getattr(settings, 'ETL_ROLE', 'undefined')
    model_names = [
        model.__name__
        for model in apps.get_app_config('indexerapp').get_models()
    ]

    return {
        'site_name': getattr(settings, 'SITE_NAME', ''),
        'role': role,
        'master_url': getattr(settings, 'ETL_MASTER_URL', None),
        'slave_urls': slave_urls,
        'peer_ids': [peer['id'] for peer in peers],
        'has_api_token': bool(getattr(settings, 'ETL_API_TOKEN', '')),
        'model_category_counts': dict(summarize_categories(model_names)),
        # Tables a peer may be asked to export one at a time, so the UI can offer
        # a per-table pull instead of the whole dictionary category.
        'sync_models': build_sync_model_options(),
        # Whether the main vocabularies may be edited here, and where they are
        # curated if not. Lets an operator see the policy without having to
        # trigger a refusal first.
        'main_writes_allowed': main_writes_allowed(),
        'main_master': main_master_label(),
        'main_master_url': main_master_url(),
    }


def build_sync_model_options(categories=('main', 'shared')):
    """Tables that can be pulled selectively, in import (dependency) order."""
    options = []
    for category in categories:
        for model in _get_category_models_in_dependency_order(category):
            options.append({
                'category': category,
                'model': model.__name__,
                'label': str(model._meta.verbose_name_plural),
            })
    return options


def normalize_category_model_selection(category, models):
    """Validate a per-table pull selection.

    Returns a sorted list of model names, or None when the whole category was
    requested. Accepts names ('Places'), labels ('indexerapp.Places') or a
    comma-separated string, so query params and JSON bodies can share the code.
    """
    if models is None:
        return None

    if isinstance(models, str):
        raw_entries = models.split(',')
    else:
        raw_entries = list(models)

    allowed = {model_name.lower(): model_name for model_name in get_category_model_names(category)}
    selected = set()
    for entry in raw_entries:
        name = str(entry or '').strip()
        if not name:
            continue
        if '.' in name:
            name = name.rsplit('.', 1)[-1]
        resolved = allowed.get(name.lower())
        if resolved is None:
            raise ValueError(f'Model {entry} does not belong to ETL category {category}.')
        selected.add(resolved)

    if not selected:
        return None

    return sorted(selected)


def expand_category_model_selection(category, selected_models):
    """Add the same-category tables a selection references through foreign keys.

    Importing only `RiteNames` would fail on its Ceremony/Sections references, so
    the dependencies travel with the selection instead of aborting the pull.
    """
    if selected_models is None:
        return None

    expanded = set(selected_models)
    pending = list(expanded)
    while pending:
        model_name = pending.pop()
        model = apps.get_model('indexerapp', model_name)
        for dependency in _get_same_category_dependencies(model, category):
            if dependency not in expanded:
                expanded.add(dependency)
                pending.append(dependency)

    return sorted(expanded)


def _selection_needs_shared_dependencies(category, selected_models):
    if category == 'shared':
        return False
    if selected_models is None:
        return True

    for model_name in selected_models:
        model = apps.get_model('indexerapp', model_name)
        for field in list(model._meta.concrete_fields) + list(model._meta.many_to_many):
            if not field.is_relation:
                continue
            related_model = field.related_model
            if related_model is None or related_model._meta.app_label != 'indexerapp':
                continue
            if get_model_category(related_model.__name__) == 'shared':
                return True

    return False


def _filter_export_payload_models(payload, selected_models):
    """Drop non-selected tables from a peer export payload.

    The peer already filters when it understands the `models` query param; this
    keeps a per-table pull honest against an older peer that ignores it.
    """
    if selected_models is None or not isinstance(payload, dict):
        return payload

    selected_labels = {f'indexerapp.{model_name}' for model_name in selected_models}
    model_payloads = [
        model_payload for model_payload in payload.get('models', []) or []
        if isinstance(model_payload, dict) and model_payload.get('model') in selected_labels
    ]

    filtered = dict(payload)
    filtered['models'] = model_payloads
    filtered['model_count'] = len(model_payloads)
    filtered['record_count'] = sum(len(model_payload.get('results') or []) for model_payload in model_payloads)
    filtered['models_filter'] = list(selected_models)
    return filtered


def _filter_deleted_payload_models(payload, selected_models):
    if selected_models is None or not isinstance(payload, dict):
        return payload

    selected_labels = {f'indexerapp.{model_name}' for model_name in selected_models}
    results = [
        record for record in payload.get('results', []) or []
        if isinstance(record, dict) and record.get('model_label') in selected_labels
    ]

    filtered = dict(payload)
    filtered['results'] = results
    filtered['count'] = len(results)
    filtered['models_filter'] = list(selected_models)
    return filtered


def _load_registry_peer_configs():
    registry_path = getattr(settings, 'ETL_PEER_REGISTRY_PATH', None)
    if not registry_path:
        return []

    path = Path(registry_path)
    if not path.exists():
        return []

    try:
        with path.open('rb') as handle:
            payload = tomllib.load(handle)
    except tomllib.TOMLDecodeError:
        return []

    instances = payload.get('instances', {}) or {}
    explicit_self_peer_id = getattr(settings, 'ETL_SELF_PEER_ID', '') or getattr(settings, 'INSTANCE_SLUG', '')
    inferred_self_peer_id = infer_instance_slug(getattr(settings, 'SETTINGS_MODULE', ''), '')
    inferred_context = bool(inferred_self_peer_id and inferred_self_peer_id != explicit_self_peer_id)
    if inferred_context:
        explicit_self_peer_id = ''
    self_peer_id = explicit_self_peer_id or inferred_self_peer_id
    self_entry = instances.get(self_peer_id, {}) if self_peer_id else {}
    if explicit_self_peer_id:
        source_peers = list(getattr(settings, 'ETL_SOURCE_PEERS', []) or self_entry.get('source_peers') or [])
        default_parent_peer = getattr(settings, 'ETL_DEFAULT_PARENT_PEER', '') or self_entry.get('default_parent_peer') or ''
    else:
        source_peers = list(self_entry.get('source_peers') or getattr(settings, 'ETL_SOURCE_PEERS', []) or [])
        default_parent_peer = self_entry.get('default_parent_peer') or getattr(settings, 'ETL_DEFAULT_PARENT_PEER', '') or ''

    if not source_peers and getattr(settings, 'ETL_ROLE', '') == 'master':
        source_peers = [peer_id for peer_id in instances.keys() if peer_id != self_peer_id]

    if default_parent_peer and default_parent_peer not in source_peers:
        source_peers.insert(0, default_parent_peer)

    peers = []
    peer_tokens = dict(getattr(settings, 'ETL_PEER_TOKENS', {}) or {})
    if self_peer_id:
        if inferred_context:
            instance_env_prefix = self_peer_id.upper().replace('-', '_')
        else:
            instance_env_prefix = getattr(settings, 'INSTANCE_ENV_PREFIX', self_peer_id.upper().replace('-', '_'))
        peer_tokens.update(
            build_registry_peer_token_map(
                env_prefix=instance_env_prefix,
                registry=instances,
                source_peers=source_peers,
                default_parent_peer=default_parent_peer,
            )
        )
    seen_urls = set()
    for peer_id in source_peers:
        peer_entry = instances.get(peer_id)
        if not peer_entry:
            continue

        normalized_url = _normalize_peer_url(peer_entry.get('public_url') or peer_entry.get('etl_url'))
        if not normalized_url or normalized_url in seen_urls:
            continue

        peers.append({
            'id': peer_entry.get('peer_id') or peer_id,
            'label': peer_entry.get('site_name') or peer_entry.get('slug') or peer_id,
            'url': normalized_url,
            'api_token': peer_tokens.get(normalized_url) or peer_tokens.get(peer_id) or getattr(settings, 'ETL_API_TOKEN', ''),
            'role': peer_entry.get('role', 'slave'),
        })
        seen_urls.add(normalized_url)

    return peers


def get_etl_peer_configs():
    registry_peers = _load_registry_peer_configs()
    if registry_peers:
        return registry_peers

    peers = []
    seen_urls = set()
    peer_tokens = getattr(settings, 'ETL_PEER_TOKENS', {}) or {}

    master_url = _normalize_peer_url(getattr(settings, 'ETL_MASTER_URL', None))
    if master_url:
        peers.append({
            'id': 'master',
            'label': 'Master',
            'url': master_url,
            'api_token': peer_tokens.get(master_url) or getattr(settings, 'ETL_API_TOKEN', ''),
        })
        seen_urls.add(master_url)

    for index, slave_url in enumerate(getattr(settings, 'ETL_SLAVE_URLS', []), start=1):
        normalized_url = _normalize_peer_url(slave_url)
        if not normalized_url or normalized_url in seen_urls:
            continue
        peers.append({
            'id': f'slave-{index}',
            'label': f'Slave {index}',
            'url': normalized_url,
            'api_token': peer_tokens.get(normalized_url) or getattr(settings, 'ETL_API_TOKEN', ''),
        })
        seen_urls.add(normalized_url)

    return peers


def resolve_etl_peer(peer_id):
    for peer in get_etl_peer_configs():
        if peer['id'] == peer_id:
            return peer
    raise ValueError(f'Unknown ETL peer: {peer_id}')


def user_can_manage_etl(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    required_permissions = [f'indexerapp.{permission}' for permission in ETL_IMPORT_PERMISSION_NAMES]
    return user.has_perms(required_permissions)


def fetch_remote_etl_json(peer_url, path, query=None, method='GET', payload=None, timeout=60, api_token=None):
    url = _build_peer_url(peer_url, path, query)
    headers = {'Accept': 'application/json'}

    api_token = api_token if api_token is not None else getattr(settings, 'ETL_API_TOKEN', '')
    if api_token:
        headers['Authorization'] = f'Token {api_token}'

    request_body = None
    if payload is not None:
        request_body = json.dumps(payload).encode('utf-8')
        headers['Content-Type'] = 'application/json'

    request = urllib_request.Request(url, data=request_body, headers=headers, method=method)

    try:
        with urllib_request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode('utf-8')
    except urllib_error.HTTPError as exc:
        detail = _extract_remote_error(exc)
        raise ETLRemoteRequestError(
            f'Remote ETL request failed for {url} ({exc.code}): {detail}',
            status_code=exc.code,
        ) from exc
    except urllib_error.URLError as exc:
        raise ValueError(f'Cannot reach ETL peer {peer_url}: {exc.reason}') from exc

    if not body:
        return {}

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise ValueError(f'Remote ETL response from {url} is not valid JSON.') from exc


def build_deleted_records_payload(category, since=None, models=None):
    if category not in SYNC_CATEGORIES:
        raise ValueError(f'Unsupported ETL category: {category}')

    selected_models = normalize_category_model_selection(category, models)

    queryset = DeletedRecord.objects.filter(category=category)
    if selected_models is not None:
        queryset = queryset.filter(
            model_label__in=[f'indexerapp.{model_name}' for model_name in selected_models]
        )
    if since is not None:
        if timezone.is_naive(since):
            since = timezone.make_aware(since, timezone.get_current_timezone())
        queryset = queryset.filter(deleted_at__gt=since)

    records = list(
        queryset.order_by('deleted_at', 'model_label', 'object_uuid').values(
            'model_label',
            'category',
            'object_uuid',
            'source_pk',
            'deleted_at',
        )
    )

    return {
        'site_name': getattr(settings, 'SITE_NAME', ''),
        'category': category,
        'since': since.isoformat() if since is not None else None,
        'models_filter': selected_models,
        'count': len(records),
        'results': [
            {
                **record,
                'object_uuid': str(record['object_uuid']),
                'deleted_at': record['deleted_at'].isoformat(),
            }
            for record in records
        ],
    }


@transaction.atomic
def apply_deleted_records_payload(category, payload):
    if category not in SYNC_CATEGORIES:
        raise ValueError(f'Unsupported ETL category: {category}')

    if not isinstance(payload, dict):
        raise ValueError('Deleted records payload must be an object.')

    payload_category = payload.get('category')
    if payload_category and payload_category != category:
        raise ValueError(f'Deleted records payload category mismatch: expected {category}, got {payload_category}.')

    results = payload.get('results', [])
    if not isinstance(results, list):
        raise ValueError('Deleted records payload must include a results list.')

    summary = {
        'category': category,
        'requested': len(results),
        'deleted': 0,
        'missing': 0,
        'skipped': 0,
        'protected': 0,
    }

    for record in results:
        if not isinstance(record, dict):
            raise ValueError('Each deleted record entry must be an object.')

        model_label = record.get('model_label')
        object_uuid = record.get('object_uuid')
        if not model_label or not object_uuid:
            summary['skipped'] += 1
            continue

        model = apps.get_model(model_label)
        if model is None or model._meta.app_label != 'indexerapp':
            summary['skipped'] += 1
            continue

        instance = model.objects.filter(uuid=object_uuid).first()
        if instance is None:
            summary['missing'] += 1
            continue

        try:
            with transaction.atomic():
                instance.delete()
        except (ProtectedError, RestrictedError):
            # Deleted on the source peer, but still referenced locally (on_delete=PROTECT).
            # Skip it rather than aborting the whole deletion batch; the source-of-truth
            # deletion record stays available for a later retry once the local references
            # are cleared.
            summary['protected'] += 1
            continue

        summary['deleted'] += 1

    return summary


def build_delta_export_payload(category, since=None, models=None):
    if category not in {'main', 'shared'}:
        raise ValueError(f'Unsupported delta export category: {category}')

    selected_models = normalize_category_model_selection(category, models)

    if since is not None and timezone.is_naive(since):
        since = timezone.make_aware(since, timezone.get_current_timezone())

    exported_models = []
    total_records = 0

    for model in _get_category_models_in_dependency_order(category):
        if selected_models is not None and model.__name__ not in selected_models:
            continue

        entry_date_field = _get_concrete_field(model, 'entry_date')
        if entry_date_field is None:
            continue

        concrete_fk_fields = [
            field for field in model._meta.concrete_fields
            if field.is_relation and field.many_to_one
        ]
        m2m_fields = list(model._meta.many_to_many)

        queryset = model.objects.all().order_by('entry_date', 'pk')
        if since is not None:
            queryset = queryset.filter(entry_date__gt=since)
        if concrete_fk_fields:
            queryset = queryset.select_related(*[field.name for field in concrete_fk_fields])
        if m2m_fields:
            queryset = queryset.prefetch_related(*[field.name for field in m2m_fields])

        results = [_serialize_instance(instance) for instance in queryset]
        if not results:
            continue

        total_records += len(results)
        exported_models.append({
            'model': model._meta.label,
            'category': category,
            'count': len(results),
            'results': results,
        })

    return {
        'site_name': getattr(settings, 'SITE_NAME', ''),
        'category': category,
        'since': since.isoformat() if since is not None else None,
        'models_filter': selected_models,
        'model_count': len(exported_models),
        'record_count': total_records,
        'models': exported_models,
    }


def build_manuscript_list_payload():
    manuscripts = Manuscripts.objects.order_by('entry_date', 'pk')

    return {
        'site_name': getattr(settings, 'SITE_NAME', ''),
        'count': manuscripts.count(),
        'results': [
            {
                'uuid': str(manuscript.uuid) if manuscript.uuid else None,
                'name': manuscript.name,
                'rism_id': manuscript.rism_id,
                'doi': manuscript.doi,
                'sync_status': manuscript.sync_status,
                'entry_date': manuscript.entry_date.isoformat() if manuscript.entry_date else None,
            }
            for manuscript in manuscripts
        ],
    }


def build_manuscript_export_payload(manuscript_uuid, inline_media=True):
    """Everything attached to one manuscript, ready for another instance.

    ``inline_media`` embeds each media file as base64, which replication needs
    to copy the files across. Public readers pass False and get each file's
    path, size and URL instead: the web server already serves the files, and
    inlining every scan makes a single manuscript weigh gigabytes.
    """
    manuscript = Manuscripts.objects.filter(uuid=manuscript_uuid).first()
    if manuscript is None:
        raise ValueError(f'Unknown manuscript uuid: {manuscript_uuid}')

    ordered_models = _get_category_models_in_dependency_order('ms')
    included_records = {'Manuscripts': [manuscript]}
    exported_models = []
    total_records = 0
    media_files = []
    seen_media_paths = set()

    for model in ordered_models:
        if model is Manuscripts:
            records = [manuscript]
        else:
            queryset = _build_manuscript_model_queryset(model, included_records)
            if queryset is None:
                continue
            records = list(queryset.order_by('entry_date', 'pk'))

        if not records:
            continue

        included_records[model.__name__] = records
        _collect_media_files_for_records(
            model, records, media_files, seen_media_paths, inline=inline_media,
        )
        serialized = [_serialize_instance(record) for record in records]
        total_records += len(serialized)
        exported_models.append({
            'model': model._meta.label,
            'category': 'ms',
            'count': len(serialized),
            'results': serialized,
        })

    return {
        'site_name': getattr(settings, 'SITE_NAME', ''),
        'category': 'ms',
        'manuscript_uuid': str(manuscript.uuid),
        'manuscript_name': manuscript.name,
        'model_count': len(exported_models),
        'record_count': total_records,
        'models': exported_models,
        'media_files': media_files,
    }


def pull_remote_category(
    peer_url,
    category,
    since=None,
    force_remote_uuids=None,
    keep_local_uuids=None,
    models=None,
    cascade_upstream=False,
    cascade_depth=None,
):
    if category not in {'main', 'shared'}:
        raise ValueError(f'Unsupported delta import category: {category}')

    if category == 'main':
        _assert_main_pull_direction(peer_url)

    requested_models = normalize_category_model_selection(category, models)
    selected_models = expand_category_model_selection(category, requested_models)

    query = {}
    if since:
        query['since'] = since
    if selected_models is not None:
        query['models'] = ','.join(selected_models)

    # The peer may itself be a relay. Refresh it before reading, or we import a
    # copy that is a sync behind the instance that actually curates the data.
    upstream_refresh = None
    if cascade_upstream:
        upstream_refresh = _request_peer_upstream_refresh(
            peer_url,
            category,
            since=since,
            models=selected_models,
            depth=cascade_depth,
        )

    shared_dependency_summary = None
    if _selection_needs_shared_dependencies(category, selected_models):
        shared_dependency_summary = _sync_shared_dependency_payload(peer_url)

    export_payload = _filter_export_payload_models(
        fetch_remote_etl_json(
            peer_url,
            f'/api/etl/{category}/export/',
            query=query or None,
            api_token=_get_peer_api_token(peer_url),
        ),
        selected_models,
    )
    deleted_payload = _filter_deleted_payload_models(
        fetch_remote_etl_json(
            peer_url,
            f'/api/etl/{category}/deleted/',
            query=query or None,
            api_token=_get_peer_api_token(peer_url),
        ),
        selected_models,
    )

    with transaction.atomic():
        if shared_dependency_summary is not None:
            import_delta_payload('shared', shared_dependency_summary['export_payload'])
            apply_deleted_records_payload('shared', shared_dependency_summary['deleted_payload'])

        import_summary = import_delta_payload(
            category,
            export_payload,
            force_remote_uuids=force_remote_uuids,
            keep_local_uuids=keep_local_uuids,
        )
        delete_summary = apply_deleted_records_payload(category, deleted_payload)

    return {
        'peer_url': _normalize_peer_url(peer_url),
        'category': category,
        'since': since,
        'requested_models': requested_models,
        'models': selected_models,
        'upstream_refresh': upstream_refresh,
        'shared_dependency_sync': shared_dependency_summary['summary'] if shared_dependency_summary is not None else None,
        'import_summary': import_summary,
        'delete_summary': delete_summary,
    }


def _sync_shared_dependency_payload(peer_url):
    export_payload = fetch_remote_etl_json(
        peer_url,
        '/api/etl/shared/export/',
        api_token=_get_peer_api_token(peer_url),
    )
    deleted_payload = fetch_remote_etl_json(
        peer_url,
        '/api/etl/shared/deleted/',
        api_token=_get_peer_api_token(peer_url),
    )

    return {
        'export_payload': export_payload,
        'deleted_payload': deleted_payload,
        'summary': {
            'category': 'shared',
            'export_record_count': export_payload.get('record_count', 0) if isinstance(export_payload, dict) else 0,
            'deleted_count': deleted_payload.get('count', 0) if isinstance(deleted_payload, dict) else 0,
        },
    }


def pull_remote_manuscript(peer_url, manuscript_uuid):
    manuscript_payload = fetch_remote_etl_json(
        peer_url,
        f'/api/etl/manuscripts/export/{manuscript_uuid}/',
        api_token=_get_peer_api_token(peer_url),
    )

    with transaction.atomic():
        import_summary = import_manuscript_payload(manuscript_payload)

    return {
        'peer_url': _normalize_peer_url(peer_url),
        'manuscript_uuid': str(manuscript_uuid),
        'import_summary': import_summary,
    }


def get_main_source_urls():
    """Peers this instance may take `main` from — its upstream, nothing else.

    Two settings can name the upstream and they do not always agree: the
    registry gives a parent peer id (limbo's parent is mpl) while
    ETL_MASTER_URL may still carry an older value from the environment
    (limbo's points straight at eCatalogus). Both are legitimately upstream —
    eCatalogus is the origin and mpl only relays it — so both are accepted. A
    sibling is in neither, and the canonical master has neither, which is what
    keeps main from ever flowing sideways or back up.
    """
    urls = set()

    parent_peer_id = getattr(settings, 'ETL_DEFAULT_PARENT_PEER', '') or ''
    if parent_peer_id:
        try:
            parent_peer = resolve_etl_peer(parent_peer_id)
        except ValueError:
            parent_peer = None
        if parent_peer is not None:
            parent_peer_url = _normalize_peer_url(parent_peer['url'])
            if parent_peer_url:
                urls.add(parent_peer_url)

    master_url = _normalize_peer_url(getattr(settings, 'ETL_MASTER_URL', None))
    if master_url:
        urls.add(master_url)

    return urls


def get_upstream_peer_url():
    """The one peer this instance receives reference data from, or None.

    `get_main_source_urls` deliberately accepts several URLs (the registry parent
    and a possibly older ETL_MASTER_URL both count as upstream) because it only
    has to answer "is this direction allowed". A cascade has to *pick* one, so
    the registry parent wins and ETL_MASTER_URL is the fallback. The canonical
    master has neither and gets None — it is the source, it refreshes from
    nobody.
    """
    parent_peer_id = getattr(settings, 'ETL_DEFAULT_PARENT_PEER', '') or ''
    if parent_peer_id:
        try:
            parent_peer = resolve_etl_peer(parent_peer_id)
        except ValueError:
            parent_peer = None
        if parent_peer is not None:
            parent_peer_url = _normalize_peer_url(parent_peer['url'])
            if parent_peer_url:
                return parent_peer_url

    return _normalize_peer_url(getattr(settings, 'ETL_MASTER_URL', None)) or None


def _resolve_cascade_depth(depth):
    """How many relay hops upstream a refresh may still travel.

    Bounded on purpose: the depth is what stops a misconfigured registry (two
    instances naming each other as parent) from bouncing a refresh between them
    forever.
    """
    if depth is None:
        depth = getattr(settings, 'ETL_UPSTREAM_REFRESH_DEPTH', 2)
    try:
        depth = int(depth)
    except (TypeError, ValueError):
        depth = 0
    return max(0, min(depth, UPSTREAM_REFRESH_MAX_DEPTH))


def refresh_category_from_upstream(category, since=None, models=None, depth=None, requested_by=None):
    """Pull `category` from this instance's own upstream, on a downstream peer's request.

    limbo pulls main from mpl, but mpl only relays it — eCatalogus is where it is
    curated. Without this step limbo receives whatever mpl happened to have last
    synced, with no way to tell that it is stale. Refreshing first makes the two
    hops behave like one.

    Never raises for an upstream problem: a relay that cannot reach its own
    parent, or that is stuck on a shared conflict, still has to serve the data it
    already has. The reason travels back in the payload so the downstream
    operator sees it in the log instead of getting a silently older copy.
    """
    if category not in {'main', 'shared'}:
        raise ValueError(f'Unsupported upstream refresh category: {category}')

    requested_by = requested_by or 'a downstream peer'
    result = {
        'category': category,
        'site_name': getattr(settings, 'SITE_NAME', ''),
        'upstream_url': None,
        'refreshed': False,
        'reason': None,
        'error': None,
        'import_summary': None,
        'delete_summary': None,
    }

    upstream_url = get_upstream_peer_url()
    if not upstream_url:
        result['reason'] = 'is_source'
        IMPORT_LOGGER.info(
            'Upstream refresh of %s requested by %s: this instance is the source, nothing to refresh.',
            category,
            requested_by,
        )
        return result

    result['upstream_url'] = upstream_url
    remaining_depth = max(0, _resolve_cascade_depth(depth) - 1)
    IMPORT_LOGGER.info(
        'Upstream refresh of %s from %s requested by %s (models=%s, since=%s, remaining_depth=%d).',
        category,
        upstream_url,
        requested_by,
        ','.join(models) if models else 'all',
        since or 'full',
        remaining_depth,
    )

    try:
        pull_result = pull_remote_category(
            upstream_url,
            category,
            since=since,
            models=models,
            cascade_upstream=remaining_depth > 0,
            cascade_depth=remaining_depth,
        )
    except ETLImportConflictError as exc:
        # Only `shared` can get here. The conflict needs a human on this
        # instance, so report it downstream rather than guessing a resolution.
        result['reason'] = 'conflict'
        result['error'] = str(exc)
        result['conflict'] = exc.conflict
        IMPORT_LOGGER.warning('Upstream refresh of %s from %s stopped on a conflict: %s', category, upstream_url, exc)
        return result
    except ValueError as exc:
        result['reason'] = 'failed'
        result['error'] = str(exc)
        IMPORT_LOGGER.warning('Upstream refresh of %s from %s failed: %s', category, upstream_url, exc)
        return result

    result['refreshed'] = True
    result['models'] = pull_result.get('models')
    result['import_summary'] = pull_result.get('import_summary')
    result['delete_summary'] = pull_result.get('delete_summary')
    # A longer chain (a relay whose parent is itself a relay) reports its own hop here.
    result['upstream_refresh'] = pull_result.get('upstream_refresh')
    IMPORT_LOGGER.info(
        'Upstream refresh of %s from %s completed: created=%d updated=%d skipped=%d deleted=%d.',
        category,
        upstream_url,
        (result['import_summary'] or {}).get('created', 0),
        (result['import_summary'] or {}).get('updated', 0),
        (result['import_summary'] or {}).get('skipped', 0),
        (result['delete_summary'] or {}).get('deleted', 0),
    )
    return result


def _request_peer_upstream_refresh(peer_url, category, since=None, models=None, depth=None):
    """Ask the peer to refresh from its own upstream before we read from it."""
    resolved_depth = _resolve_cascade_depth(depth)
    if resolved_depth <= 0:
        return {
            'requested': False,
            'refreshed': False,
            'reason': 'depth_exhausted',
            'peer_url': _normalize_peer_url(peer_url),
        }

    IMPORT_LOGGER.info(
        'Asking %s to refresh %s from its own upstream before pulling (depth=%d).',
        _normalize_peer_url(peer_url),
        category,
        resolved_depth,
    )

    try:
        payload = fetch_remote_etl_json(
            peer_url,
            f'/api/etl/{category}/refresh-upstream/',
            method='POST',
            payload={'since': since, 'models': models, 'depth': resolved_depth},
            timeout=getattr(settings, 'ETL_UPSTREAM_REFRESH_TIMEOUT', 900),
            api_token=_get_peer_api_token(peer_url),
        )
    except ValueError as exc:
        # The peer may be unreachable, still on a version without the endpoint,
        # or mid-conflict. None of that should cost us the rows it already has.
        reason = 'unsupported' if getattr(exc, 'status_code', None) == 404 else 'failed'
        IMPORT_LOGGER.warning('Upstream refresh on %s could not run (%s): %s', peer_url, reason, exc)
        return {
            'requested': True,
            'refreshed': False,
            'reason': reason,
            'error': str(exc),
            'peer_url': _normalize_peer_url(peer_url),
        }

    if not isinstance(payload, dict):
        payload = {}

    return {'requested': True, 'peer_url': _normalize_peer_url(peer_url), **payload}


def _assert_main_pull_direction(peer_url):
    """`main` may only ever flow downstream, from this instance's upstream.

    Without this an instance could pull vocabularies from a sibling or, worse,
    eCatalogus could pull them from a slave — the two-way sync the categories
    were designed to avoid. mpl is both a slave of eCatalogus and the parent of
    limbo, so the rule is 'from upstream', not 'from the canonical master'.
    """
    allowed_urls = get_main_source_urls()
    requested_url = _normalize_peer_url(peer_url)

    if not allowed_urls:
        raise ValueError(
            f'This instance has no upstream peer, so it does not pull main dictionaries — '
            f'they are curated here and flow outwards. '
            f'({main_master_label()} is the source of truth: {main_master_url()})'
        )

    if requested_url not in allowed_urls:
        raise ValueError(
            f'Main dictionaries may only be pulled from this instance\'s upstream '
            f'({", ".join(sorted(allowed_urls))}), not from {requested_url}. They are '
            f'curated in {main_master_label()} ({main_master_url()}) and travel '
            f'downstream only.'
        )


@transaction.atomic
def import_delta_payload(category, payload, force_remote_uuids=None, keep_local_uuids=None):
    if category not in {'main', 'shared'}:
        raise ValueError(f'Unsupported delta import category: {category}')

    return _import_models_payload(
        category,
        payload,
        force_remote_uuids=force_remote_uuids,
        keep_local_uuids=keep_local_uuids,
    )


@transaction.atomic
def import_manuscript_payload(payload):
    summary = _import_models_payload('ms', payload)
    summary['media_summary'] = _import_media_files(payload.get('media_files', []))
    return summary


@transaction.atomic
def resolve_shared_conflict(
    peer_url,
    category,
    conflict_payload,
    resolution,
    since=None,
    force_remote_uuids=None,
    keep_local_uuids=None,
    models=None,
):
    if resolution == 'close':
        return {
            'resolution': 'close',
            'applied': False,
            'force_remote_uuids': sorted(_normalize_resolution_uuid_set(force_remote_uuids)),
            'keep_local_uuids': sorted(_normalize_resolution_uuid_set(keep_local_uuids)),
        }

    if resolution not in {'apply_remote', 'keep_local'}:
        raise ValueError(f'Unsupported conflict resolution: {resolution}')

    if category != 'shared':
        raise ValueError('Conflict resolution workflow currently supports only shared category pulls.')

    if not peer_url:
        raise ValueError('Conflict resolution requires a peer URL.')

    if not isinstance(conflict_payload, dict):
        raise ValueError('Conflict payload must be an object.')

    object_uuid = conflict_payload.get('object_uuid')
    if not object_uuid:
        raise ValueError('Conflict payload must include object_uuid.')

    force_remote_uuids = _normalize_resolution_uuid_set(force_remote_uuids)
    keep_local_uuids = _normalize_resolution_uuid_set(keep_local_uuids)

    if resolution == 'apply_remote':
        keep_local_uuids.discard(object_uuid)
        force_remote_uuids.add(object_uuid)
    elif resolution == 'keep_local':
        force_remote_uuids.discard(object_uuid)
        keep_local_uuids.add(object_uuid)

    try:
        pull_result = pull_remote_category(
            peer_url,
            category,
            since=since,
            force_remote_uuids=force_remote_uuids,
            keep_local_uuids=keep_local_uuids,
            models=models,
        )
    except ETLImportConflictError as exc:
        raise ETLImportConflictError(
            str(exc),
            conflict=exc.conflict,
            extra_payload={
                'force_remote_uuids': sorted(force_remote_uuids),
                'keep_local_uuids': sorted(keep_local_uuids),
            },
        ) from exc

    return {
        'resolution': resolution,
        'applied': resolution == 'apply_remote',
        'kept_local': resolution == 'keep_local',
        'pull_result': pull_result,
        'force_remote_uuids': sorted(force_remote_uuids),
        'keep_local_uuids': sorted(keep_local_uuids),
    }


def _import_models_payload(category, payload, force_remote_uuids=None, keep_local_uuids=None):
    if category not in {'main', 'shared', 'ms'}:
        raise ValueError(f'Unsupported delta import category: {category}')

    if not isinstance(payload, dict):
        raise ValueError('Request body must be an object.')

    model_payloads = payload.get('models')
    if not isinstance(model_payloads, list):
        raise ValueError('Request body must include a models list.')

    force_remote_uuids = set(force_remote_uuids or [])
    keep_local_uuids = set(keep_local_uuids or [])

    summary = {
        'category': category,
        'model_count': 0,
        'created': 0,
        'updated': 0,
        'skipped': 0,
        'models': [],
    }

    dependency_order = {
        model._meta.label: index
        for index, model in enumerate(_get_category_models_in_dependency_order(category))
    }

    ordered_model_payloads = sorted(
        model_payloads,
        key=lambda model_payload: dependency_order.get(model_payload.get('model'), len(dependency_order)),
    )

    for model_payload in ordered_model_payloads:
        model_label = model_payload.get('model')
        if not model_label:
            raise ValueError('Each model payload must include model.')

        model = apps.get_model(model_label)
        if model is None or model._meta.app_label != 'indexerapp':
            raise ValueError(f'Unknown ETL model: {model_label}')

        model_name = model.__name__
        if get_model_category(model_name) != category:
            raise ValueError(f'Model {model_label} does not belong to category {category}.')

        records = model_payload.get('results', [])
        if not isinstance(records, list):
            raise ValueError(f'Model {model_label} results must be a list.')

        model_summary = _import_model_records(
            model,
            category,
            records,
            force_remote_uuids=force_remote_uuids,
            keep_local_uuids=keep_local_uuids,
        )
        summary['model_count'] += 1
        summary['created'] += model_summary['created']
        summary['updated'] += model_summary['updated']
        summary['skipped'] += model_summary['skipped']
        summary['models'].append(model_summary)

    return summary


#: `main`-category models whose numeric id is published over the API
#: (see apiv1.dictionaries.EXPOSE_LOCAL_ID_SLUGS) and therefore must stay
#: identical across instances instead of being locally autoincremented.
#: main_guard.py already stops these models being edited anywhere but the
#: canonical master; this is the matching piece on the receiving end.
MODELS_WITH_STABLE_ID = {'Formulas', 'RiteNames'}


def _import_model_records(model, category, records, force_remote_uuids=None, keep_local_uuids=None):
    model_summary = {
        'model': model._meta.label,
        'created': 0,
        'updated': 0,
        'skipped': 0,
        'count': len(records),
    }

    force_remote_uuids = set(force_remote_uuids or [])
    keep_local_uuids = set(keep_local_uuids or [])

    created_uuids = []
    updated_records = []

    pending_records = list(records)
    last_error = None

    while pending_records:
        next_pending = []
        progress_made = False

        for record in pending_records:
            if not isinstance(record, dict):
                raise ValueError(f'Each record for {model._meta.label} must be an object.')

            record_uuid = record.get('uuid')
            if not record_uuid:
                raise ValueError(f'Record for {model._meta.label} is missing uuid.')

            try:
                attrs, m2m_values, self_referential_attnames = _prepare_import_values(model, record)
            except ValueError as exc:
                next_pending.append(record)
                last_error = exc
                continue

            existing = model.objects.filter(uuid=record_uuid).first()

            if category == 'shared' and existing is not None and record_uuid in keep_local_uuids:
                model_summary['skipped'] += 1
                progress_made = True
                continue

            if category == 'shared' and existing is not None:
                for attname, target_attname in self_referential_attnames:
                    attrs[attname] = getattr(existing, target_attname)
                _check_shared_conflict(
                    existing,
                    attrs,
                    m2m_values,
                    incoming_record=record,
                    force_remote=record_uuid in force_remote_uuids,
                )

            if existing is None:
                create_values = _get_create_values(model, attrs)
                if model.__name__ in MODELS_WITH_STABLE_ID and record.get('id') is not None:
                    create_values['id'] = record['id']
                instance = model.objects.create(**create_values)
                for attname, target_attname in self_referential_attnames:
                    attrs[attname] = getattr(instance, target_attname)
                if attrs:
                    model.objects.filter(pk=instance.pk).update(**attrs)
                instance.refresh_from_db()
                _apply_m2m_values(instance, m2m_values)
                model_summary['created'] += 1
                created_uuids.append(str(record_uuid))
                progress_made = True
                continue

            for attname, target_attname in self_referential_attnames:
                attrs[attname] = getattr(existing, target_attname)

            changed_fields = _changed_fields(existing, attrs, m2m_values)
            if not changed_fields:
                model_summary['skipped'] += 1
                progress_made = True
                continue

            if attrs:
                model.objects.filter(pk=existing.pk).update(**attrs)
            existing.refresh_from_db()
            _apply_m2m_values(existing, m2m_values)
            model_summary['updated'] += 1
            updated_records.append({'uuid': str(record_uuid), 'fields': changed_fields})
            progress_made = True

        if not next_pending:
            break
        if not progress_made:
            raise last_error or ValueError(f'Unable to import records for {model._meta.label}.')

        pending_records = next_pending

    if _log_model_import_changes(model, created_uuids, updated_records):
        model_summary['created_uuids'] = created_uuids
        model_summary['updated_records'] = updated_records

    return model_summary


def _get_import_log_threshold():
    raw_value = getattr(settings, 'ETL_IMPORT_LOG_MAX_RECORDS', 100)
    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return 100


def _log_model_import_changes(model, created_uuids, updated_records):
    """Log per-record detail for a model, unless the batch is too large.

    Returns True when per-record detail was emitted, so the caller can attach the
    same lists to the import summary. A first sync or a backfill touches millions of
    rows; writing a line per record there would flood the log file and the Celery
    result payload, so anything above ETL_IMPORT_LOG_MAX_RECORDS collapses to a
    single count line.
    """
    changed_count = len(created_uuids) + len(updated_records)
    if not changed_count:
        return False

    threshold = _get_import_log_threshold()
    label = model._meta.label

    if 0 <= threshold < changed_count:
        IMPORT_LOGGER.info(
            '%s: created=%d updated=%d (per-record detail suppressed, above ETL_IMPORT_LOG_MAX_RECORDS=%d)',
            label,
            len(created_uuids),
            len(updated_records),
            threshold,
        )
        return False

    for uuid_value in created_uuids:
        IMPORT_LOGGER.info('%s created uuid=%s', label, uuid_value)

    for entry in updated_records:
        IMPORT_LOGGER.info(
            '%s updated uuid=%s fields=%s',
            label,
            entry['uuid'],
            ','.join(entry['fields']) or '-',
        )

    return True


def _prepare_import_values(model, record):
    attrs = {}
    m2m_values = {}
    self_referential_attnames = []
    record_uuid = record.get('uuid')

    for field in model._meta.concrete_fields:
        if field.primary_key:
            continue

        if field.is_relation and field.many_to_one:
            # Modern FK fields are already named e.g. "parent_colour_uuid", matching
            # _serialize_instance's payload key directly. Older-style fields (bare
            # "parent_colour") get the uuid under a separate "<name>_uuid" key instead.
            uuid_key = field.name if field.name.endswith('_uuid') else f'{field.name}_uuid'
            if uuid_key in record and record[uuid_key] is not None:
                related_object = field.related_model.objects.filter(uuid=record[uuid_key]).first()
                if related_object is None:
                    if field.related_model == model and record[uuid_key] == record_uuid:
                        self_referential_attnames.append((field.attname, field.target_field.attname))
                        continue
                    raise ValueError(
                        f'Missing related object for {model._meta.label}.{field.name} with uuid={record[uuid_key]}'
                    )
                attrs[field.attname] = getattr(related_object, field.target_field.attname)
                continue

            if field.name in record:
                attrs[field.attname] = field.target_field.to_python(record[field.name])
            continue

        if field.name in record:
            attrs[field.name] = _coerce_field_value(field, record[field.name])

    for field in model._meta.many_to_many:
        uuid_key = f'{field.name}_uuids'
        if uuid_key in record:
            uuids = record[uuid_key] or []
            related_objects = list(field.related_model.objects.filter(uuid__in=uuids))
            found_by_uuid = {str(related_object.uuid): related_object for related_object in related_objects}
            missing = [uuid_value for uuid_value in uuids if uuid_value not in found_by_uuid]
            if missing:
                raise ValueError(
                    f'Missing related M2M objects for {model._meta.label}.{field.name}: {", ".join(missing)}'
                )
            m2m_values[field.name] = [found_by_uuid[uuid_value] for uuid_value in uuids]
            continue

        if field.name in record:
            ids = record[field.name] or []
            m2m_values[field.name] = list(field.related_model.objects.filter(pk__in=ids))

    return attrs, m2m_values, self_referential_attnames


def _coerce_field_value(field, value):
    if value is None:
        return None

    internal_type = field.get_internal_type()
    if internal_type == 'DateTimeField' and isinstance(value, str):
        parsed = parse_datetime(value)
        if parsed is None:
            parsed_date = parse_date(value)
            if parsed_date is not None:
                parsed = timezone.datetime.combine(parsed_date, timezone.datetime.min.time())
        if parsed is None:
            raise ValueError(f'Invalid datetime value for {field.name}: {value}')
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
        return parsed

    if internal_type == 'DateField' and isinstance(value, str):
        parsed = parse_date(value)
        if parsed is None:
            raise ValueError(f'Invalid date value for {field.name}: {value}')
        return parsed

    return field.to_python(value)


def _get_create_values(model, attrs):
    create_values = {}
    for field in model._meta.concrete_fields:
        if field.primary_key:
            continue
        if field.attname in attrs:
            create_values[field.attname] = attrs[field.attname]
        elif field.name in attrs:
            create_values[field.name] = attrs[field.name]
    return create_values


def _apply_m2m_values(instance, m2m_values):
    for field_name, related_objects in m2m_values.items():
        getattr(instance, field_name).set(related_objects)


def _changed_fields(instance, attrs, m2m_values):
    changed = []

    for key, expected_value in attrs.items():
        current_value = _get_comparable_instance_value(instance, key)
        if current_value != expected_value:
            changed.append(key)

    for field_name, related_objects in m2m_values.items():
        current_ids = list(getattr(instance, field_name).order_by('pk').values_list('pk', flat=True))
        expected_ids = sorted(related_object.pk for related_object in related_objects)
        if current_ids != expected_ids:
            changed.append(field_name)

    return changed


def _is_noop(instance, attrs, m2m_values):
    return not _changed_fields(instance, attrs, m2m_values)


def _get_comparable_instance_value(instance, key):
    field_name = key[:-3] if key.endswith('_id') else key
    try:
        field = instance._meta.get_field(field_name)
    except Exception:
        field = None

    current_value = getattr(instance, key)
    if field is not None and field.get_internal_type() in {'FileField', 'ImageField'}:
        return current_value.name if current_value else None

    return current_value


def _check_shared_conflict(existing, attrs, m2m_values, incoming_record=None, force_remote=False):
    if force_remote:
        return

    incoming_version = attrs.get('version')
    current_version = getattr(existing, 'version', None)

    if incoming_version is None:
        raise ETLImportConflictError(
            f'Shared import for {existing._meta.label} requires version.',
            conflict=_build_shared_conflict_payload(
                existing,
                incoming_record or {},
                reason='missing_version',
                incoming_version=incoming_version,
                current_version=current_version,
            ),
        )

    if current_version is None:
        return

    if incoming_version < current_version:
        raise ETLImportConflictError(
            f'Conflict for {existing._meta.label} uuid={existing.uuid}: incoming version {incoming_version} '
            f'is older than current version {current_version}.',
            conflict=_build_shared_conflict_payload(
                existing,
                incoming_record or {},
                reason='stale_version',
                incoming_version=incoming_version,
                current_version=current_version,
            ),
        )

    if incoming_version == current_version and not _is_noop(existing, attrs, m2m_values):
        raise ETLImportConflictError(
            f'Conflict for {existing._meta.label} uuid={existing.uuid}: incoming payload differs at version {incoming_version}.',
            conflict=_build_shared_conflict_payload(
                existing,
                incoming_record or {},
                reason='payload_diff',
                incoming_version=incoming_version,
                current_version=current_version,
            ),
        )


def _build_shared_conflict_payload(existing, incoming_record, reason, incoming_version, current_version):
    local_record = _serialize_instance(existing)
    differences = []

    for key in sorted(set(local_record.keys()) | set(incoming_record.keys())):
        local_value = _normalize_conflict_value(local_record.get(key))
        incoming_value = _normalize_conflict_value(incoming_record.get(key))
        if local_value == incoming_value:
            continue

        differences.append(
            {
                'field': key,
                'local': local_value,
                'incoming': incoming_value,
            }
        )

    return {
        'reason': reason,
        'model': existing._meta.label,
        'object_uuid': str(existing.uuid),
        'incoming_version': incoming_version,
        'current_version': current_version,
        'local_record': local_record,
        'incoming_record': incoming_record,
        'differences': differences,
    }


def _normalize_conflict_value(value):
    if isinstance(value, list):
        return sorted(_normalize_conflict_value(item) for item in value)
    if isinstance(value, dict):
        return {
            str(key): _normalize_conflict_value(item)
            for key, item in sorted(value.items())
        }
    return value


def _normalize_resolution_uuid_set(uuid_values):
    normalized = set()
    for uuid_value in uuid_values or []:
        if uuid_value is None:
            continue
        normalized.add(str(uuid_value))
    return normalized


def _get_category_models_in_dependency_order(category):
    ordered_models = []
    category_model_names = [
        model_name for model_name in get_sync_model_names()
        if get_model_category(model_name) == category
    ]
    remaining = {
        model_name: _get_same_category_dependencies(apps.get_model('indexerapp', model_name), category)
        for model_name in category_model_names
    }
    resolved = set()

    while remaining:
        ready = sorted(
            model_name
            for model_name, dependencies in remaining.items()
            if dependencies.issubset(resolved)
        )
        if not ready:
            ready = sorted(remaining)

        for model_name in ready:
            ordered_models.append(apps.get_model('indexerapp', model_name))
            resolved.add(model_name)
            remaining.pop(model_name)

    return ordered_models


def _get_same_category_dependencies(model, category):
    dependencies = set()
    for field in model._meta.concrete_fields:
        if not field.is_relation or not field.many_to_one:
            continue

        related_model = field.related_model
        if related_model is None or related_model._meta.app_label != 'indexerapp':
            continue
        if related_model.__name__ == model.__name__:
            continue
        if get_model_category(related_model.__name__) != category:
            continue

        dependencies.add(related_model.__name__)

    for field in model._meta.many_to_many:
        related_model = field.related_model
        if related_model is None or related_model._meta.app_label != 'indexerapp':
            continue
        if related_model.__name__ == model.__name__:
            continue
        if get_model_category(related_model.__name__) != category:
            continue

        dependencies.add(related_model.__name__)

    return dependencies


def _build_manuscript_model_queryset(model, included_records):
    manuscript_fk_names = [
        field
        for field in model._meta.concrete_fields
        if field.is_relation and field.many_to_one and getattr(field.related_model, '__name__', None) == 'Manuscripts'
    ]
    manuscript_records = included_records.get('Manuscripts', [])
    if manuscript_fk_names and manuscript_records:
        query = Q()
        for field in manuscript_fk_names:
            lookup_values = {
                getattr(record, field.target_field.attname)
                for record in manuscript_records
            }
            query |= Q(**{f'{field.name}__in': lookup_values})
        return model.objects.filter(query).distinct()

    dependency_queries = Q()
    found_dependency = False
    for field in model._meta.concrete_fields:
        if not field.is_relation or not field.many_to_one:
            continue

        related_model = field.related_model
        if related_model is None or related_model._meta.app_label != 'indexerapp':
            continue

        related_records = included_records.get(related_model.__name__)
        if not related_records:
            continue

        lookup_values = {
            getattr(record, field.target_field.attname)
            for record in related_records
        }
        dependency_queries |= Q(**{f'{field.name}__in': lookup_values})
        found_dependency = True

    if not found_dependency:
        return None

    return model.objects.filter(dependency_queries).distinct()


def _serialize_instance(instance):
    payload = {}
    relation_shadow_field_names = {
        f'{field.name}_uuid'
        for field in instance._meta.concrete_fields
        if field.is_relation and field.many_to_one
    }

    for field in instance._meta.concrete_fields:
        if field.name in relation_shadow_field_names:
            continue

        value = getattr(instance, field.attname)

        if field.is_relation and field.many_to_one:
            try:
                related_object = getattr(instance, field.name)
            except field.related_model.DoesNotExist:
                related_object = None

            if related_object is not None and hasattr(related_object, field.target_field.attname):
                value = getattr(related_object, field.target_field.attname)

            payload[field.name] = _serialize_value(value)

            if related_object is not None and hasattr(related_object, 'uuid') and not field.name.endswith('_uuid'):
                payload[f'{field.name}_uuid'] = _serialize_value(getattr(related_object, 'uuid', None))
            continue

        if field.get_internal_type() in {'FileField', 'ImageField'}:
            payload[field.name] = value.name if value else None
            continue

        payload[field.name] = _serialize_value(value)

    for field in instance._meta.many_to_many:
        related_objects = list(getattr(instance, field.name).all())
        payload[field.name] = [related_object.pk for related_object in related_objects]
        if related_objects and hasattr(related_objects[0], 'uuid'):
            payload[f'{field.name}_uuids'] = [
                _serialize_value(getattr(related_object, 'uuid', None))
                for related_object in related_objects
            ]
        else:
            payload[f'{field.name}_uuids'] = []

    return payload


def _collect_media_files_for_records(model, records, media_files, seen_media_paths, inline=True):
    file_fields = [
        field for field in model._meta.concrete_fields
        if field.get_internal_type() in {'FileField', 'ImageField'}
    ]
    if not file_fields:
        return

    for record in records:
        for field in file_fields:
            field_file = getattr(record, field.name)
            file_name = getattr(field_file, 'name', None)
            if not file_name or file_name in seen_media_paths:
                continue
            if not field_file.storage.exists(file_name):
                continue

            if not inline:
                media_files.append({
                    'path': file_name,
                    'size': field_file.storage.size(file_name),
                    'url': field_file.storage.url(file_name),
                })
                seen_media_paths.add(file_name)
                continue

            with field_file.storage.open(file_name, 'rb') as handle:
                content = handle.read()

            media_files.append({
                'path': file_name,
                'content_base64': base64.b64encode(content).decode('ascii'),
            })
            seen_media_paths.add(file_name)


def _import_media_files(media_files):
    summary = {
        'count': 0,
        'created': 0,
        'updated': 0,
        'skipped': 0,
    }
    if not media_files:
        return summary
    if not isinstance(media_files, list):
        raise ValueError('media_files must be a list.')

    for media_file in media_files:
        if not isinstance(media_file, dict):
            raise ValueError('Each media file entry must be an object.')

        relative_path = _normalize_media_relative_path(media_file.get('path'))
        encoded_content = media_file.get('content_base64')
        if not relative_path or encoded_content is None:
            raise ValueError('Each media file entry must include path and content_base64.')

        try:
            content = base64.b64decode(encoded_content)
        except Exception as exc:
            raise ValueError(f'Invalid base64 payload for media file {relative_path}.') from exc

        target_path = os.path.join(settings.MEDIA_ROOT, *relative_path.split('/'))
        os.makedirs(os.path.dirname(target_path), exist_ok=True)

        summary['count'] += 1
        if os.path.exists(target_path):
            with open(target_path, 'rb') as existing_handle:
                if existing_handle.read() == content:
                    summary['skipped'] += 1
                    continue
            summary['updated'] += 1
        else:
            summary['created'] += 1

        with open(target_path, 'wb') as target_handle:
            target_handle.write(content)

    return summary


def _normalize_media_relative_path(path):
    if not path:
        return None

    normalized = str(path).replace('\\', '/').lstrip('/')
    parts = [part for part in normalized.split('/') if part]
    if not parts or any(part in {'.', '..'} for part in parts):
        raise ValueError(f'Invalid media file path: {path}')

    return '/'.join(parts)


def _serialize_value(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return str(value) if value.__class__.__name__ == 'UUID' else value


def _get_concrete_field(model, field_name):
    for field in model._meta.concrete_fields:
        if field.name == field_name:
            return field
    return None


def _normalize_peer_url(peer_url):
    if not peer_url:
        return None
    return str(peer_url).rstrip('/')


def _build_peer_url(peer_url, path, query=None):
    normalized_url = _normalize_peer_url(peer_url)
    normalized_path = '/' + str(path).lstrip('/')
    url = normalized_url + normalized_path
    if query:
        encoded_query = urllib_parse.urlencode({key: value for key, value in query.items() if value not in (None, '')})
        if encoded_query:
            url = f'{url}?{encoded_query}'
    return url


def _get_peer_api_token(peer_url):
    normalized_url = _normalize_peer_url(peer_url)
    peer_tokens = getattr(settings, 'ETL_PEER_TOKENS', {}) or {}
    return peer_tokens.get(normalized_url) or getattr(settings, 'ETL_API_TOKEN', '')


def _extract_remote_error(exc):
    try:
        body = exc.read().decode('utf-8')
    except Exception:
        return exc.reason or 'Unknown remote error'

    if not body:
        return exc.reason or 'Unknown remote error'

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return body

    if isinstance(payload, dict):
        return payload.get('detail') or payload.get('error') or body
    return body

