"""
Django settings base — shared configuration for all eCatalogus instances.

Import this from instance-specific settings files (settings_liturgica.py,
settings_main.py). Do NOT import directly in Django — always use an
instance-specific settings file.

Instance-specific values (NOT here):
  SECRET_KEY, DEBUG, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS,
  CORS_ALLOWED_ORIGINS, DATABASES, STATICFILES_DIRS
"""

from pathlib import Path
import os
import re
import shlex

BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_env_line(raw_line):
    line = raw_line.strip()
    if not line or line.startswith('#'):
        return None, None

    if line.startswith('export '):
        line = line[7:].strip()

    if '=' not in line:
        return None, None

    key, value = line.split('=', 1)
    key = key.strip()
    value = value.strip()
    if not key:
        return None, None

    if value and value[0] in {'"', "'"}:
        try:
            value = shlex.split(value)[0]
        except ValueError:
            pass

    return key, value


def _load_env_file(env_path, *, override_keys=None):
    if not env_path.exists():
        return

    override_keys = override_keys or set()
    for raw_line in env_path.read_text(encoding='utf-8').splitlines():
        key, value = _parse_env_line(raw_line)
        if key is None:
            continue
        if key in os.environ and key not in override_keys:
            continue
        os.environ[key] = value


_INITIAL_ENV_KEYS = set(os.environ)
_load_env_file(BASE_DIR / '.env')

_module_name = os.getenv('DJANGO_SETTINGS_MODULE', '')
_instance_env_name = None

if '.' in _module_name:
    _module_short_name = _module_name.rsplit('.', 1)[-1]
else:
    _module_short_name = _module_name

if _module_short_name.startswith('settings_'):
    _instance_slug = _module_short_name[len('settings_'):].strip()
    if _instance_slug:
        _instance_env_name = f'.env.{_instance_slug}'

if _instance_env_name is not None:
    _load_env_file(
        BASE_DIR / _instance_env_name,
        override_keys={key for key in os.environ if key not in _INITIAL_ENV_KEYS},
    )


def csv_env(name, default=""):
    return [item.strip() for item in os.getenv(name, default).split(',') if item.strip()]


def bool_env(name, default="0"):
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _clean_env_runtime_value(raw_value):
    if raw_value is None:
        return ''

    value = str(raw_value).strip()
    if not value:
        return ''

    if value[0] in {'"', "'"}:
        try:
            parsed = shlex.split(value)
        except ValueError:
            parsed = None
        if parsed:
            return parsed[0].strip()

    value = re.split(r'\s+#', value, maxsplit=1)[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1].strip()
    return value


def text_env(*names, default=''):
    for name in names:
        raw_value = os.getenv(name)
        cleaned = _clean_env_runtime_value(raw_value)
        if cleaned != '':
            return cleaned
    return default


SESSION_COOKIE_DOMAIN_DYNAMIC = csv_env(
    'SESSION_COOKIE_DOMAIN_DYNAMIC',
    '.hostline.net.pl,.ispan.pl',
)
CORS_ALLOW_CREDENTIALS = True
SESSION_COOKIE_HTTPONLY = False
SESSION_COOKIE_SAMESITE = None
CSRF_COOKIE_SAMESITE = None
ETL_USE_CELERY = bool_env('ETL_USE_CELERY', '1')

# Per-record ETL import logging kicks in only for small batches. Above this many
# changed records in a single model, the import logs one summary line instead, so a
# first sync or a backfill cannot fill the disk. Set to 0 to always summarise, or to
# -1 for unlimited per-record detail.
try:
    ETL_IMPORT_LOG_MAX_RECORDS = int(text_env('ETL_IMPORT_LOG_MAX_RECORDS', default='100'))
except ValueError:
    ETL_IMPORT_LOG_MAX_RECORDS = 100

# How many relay hops a cascading pull may refresh. A pull from a peer that only
# relays reference data (mpl receives main from eCatalogus) first asks that peer
# to catch up, so this instance never imports a copy that is one sync behind.
# eCatalogus -> mpl -> limbo needs 1; the default leaves room for one more level.
try:
    ETL_UPSTREAM_REFRESH_DEPTH = int(text_env('ETL_UPSTREAM_REFRESH_DEPTH', default='2'))
except ValueError:
    ETL_UPSTREAM_REFRESH_DEPTH = 2

# The relay pulls from its own upstream while this instance waits, so this has to
# allow for a full sync there — far longer than an ordinary ETL request.
try:
    ETL_UPSTREAM_REFRESH_TIMEOUT = int(text_env('ETL_UPSTREAM_REFRESH_TIMEOUT', default='900'))
except ValueError:
    ETL_UPSTREAM_REFRESH_TIMEOUT = 900

# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'indexerapp.apps.IndexerappConfig',
    'etlapp.apps.EtlappConfig',
    'apiv1.apps.ApiV1Config',
    'analysisapp.apps.AnalysisappConfig',
    'data_browser',
    'admin_searchable_dropdown',
    # 'jquery',
    'dal',
    'dal_select2',
    'corsheaders',
    'drf_spectacular',
    'rest_framework_datatables',
    'django_filters',
    'modelclone',
    'iommi',
    #'osm_field'
    #'zotero'
    'captcha',
    'import_export',
]

REST_FRAMEWORK = {
    'DEFAULT_RENDERER_CLASSES': (
        'rest_framework.renderers.JSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',
        'rest_framework_datatables.renderers.DatatablesRenderer',
    ),
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    # Session for the browser UI, HTTP Basic for machine-to-machine callers such
    # as ritus-indexer. Basic skips CSRF, session does not — both are safe.
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework.authentication.SessionAuthentication',
        'rest_framework.authentication.BasicAuthentication',
    ),
    # Fail closed on writes. Viewsets that need a different policy override it.
    'DEFAULT_PERMISSION_CLASSES': (
        'indexerapp.api_access.PublicReadOrEditorWrite',
    ),
    'DEFAULT_FILTER_BACKENDS': (
        'rest_framework_datatables.filters.DatatablesFilterBackend',
    ),
    'DEFAULT_PAGINATION_CLASS': 'rest_framework_datatables.pagination.DatatablesPageNumberPagination',
    'PAGE_SIZE': 50,
    'EXCEPTION_HANDLER': 'indexerapp.exceptions.custom_exception_handler',
    # AnonRateThrottle returns no cache key for authenticated requests, so ETL
    # token clients and logged-in integrations are never throttled. Only
    # anonymous public traffic is.
    'DEFAULT_THROTTLE_CLASSES': (
        'rest_framework.throttling.AnonRateThrottle',
    ),
    # Generous enough that a human browsing the catalogue never notices — one
    # manuscript page fires ~20 requests — but low enough to cap a scraper.
    # NOTE: with the LocMemCache backend these counters are per gunicorn worker,
    # so the effective limit is (rate x worker count). Point CACHES['default'] at
    # Redis if you need the rate to be exact.
    'DEFAULT_THROTTLE_RATES': {
        'anon': os.getenv('API_ANON_THROTTLE_RATE', '600/min'),
        'anon_expensive': os.getenv('API_ANON_EXPENSIVE_THROTTLE_RATE', '60/min'),
        # The public API v1 is for other systems, not for the site's own pages,
        # so anonymous harvesting there gets a much smaller budget. Integrations
        # that need more authenticate and are not throttled at all.
        'api_v1_anon': os.getenv('API_V1_ANON_THROTTLE_RATE', '15/min'),
    },
}

# Bulk imports legitimately post multi-megabyte JSON payloads. Anonymous callers
# cannot reach any write endpoint, so a high ceiling costs us nothing.
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv('DATA_UPLOAD_MAX_MEMORY_SIZE', str(256 * 1024 * 1024)))

DATATABLES = {
    'IGNORE_VALIDATION_ERRORS': True,
}

REST_FRAMEWORK_DATATABLES = {
    'ignore_validation_errors': True,
    'always_serialize': '__all__',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'eCatalogus API',
    'DESCRIPTION': (
        'Two APIs live here.\n\n'
        '**Public API v1** (`/api/v1/`) is the interoperability surface for other '
        'digital humanities systems: read manuscripts, their full descriptions and the '
        'controlled vocabularies; create manuscripts and bulk-import content. '
        'Reads are open. Writes need an eCatalogus account sent as HTTP Basic '
        'authentication over HTTPS.\n\n'
        '**ETL** (`/api/etl/`) is internal replication between eCatalogus instances. '
        'It authenticates with a shared per-instance token and is not intended for '
        'third parties.\n\n'
        '### Instances\n\n'
        'Every instance serves the same API over its own data:\n\n'
        '| Instance | Base URL |\n'
        '|---|---|\n'
        '| eCatalogus | `https://ecatalogus.ispan.pl/api/v1/` |\n'
        '| MPL Limbo | `https://limbo.monumenta-poloniae-liturgica.ispan.pl/api/v1/` |\n'
        '| Liturgica Poloniae | `https://monumenta-poloniae-liturgica.ispan.pl/api/v1/` |\n'
        '| Canon Missae | `https://canon-missae.ispan.pl/api/v1/` |\n'
        '| Corpus Liturgicum | `https://corpus-liturgicum.org/api/v1/` |\n\n'
        'The controlled vocabularies are curated on eCatalogus and replicated to every '
        'instance, so their UUIDs are identical everywhere. A manuscript\'s UUID belongs '
        'to the instance that holds it.\n\n'
        '### Quick start\n\n'
        '```\n'
        'curl https://limbo.monumenta-poloniae-liturgica.ispan.pl/api/v1/manuscripts/?search=Tinecense\n'
        '```\n\n'
        '### Access\n\n'
        '* **Reading** needs no account and no key. Anonymous traffic is limited to 15 '
        'requests per minute; authenticated callers are not limited.\n'
        '* **Writing** needs an eCatalogus account in the `api_importers` group, sent as '
        'HTTP Basic. Ask the eCatalogus administrator to create the account or add yours '
        'to the group. Use *Authorize* above to try the write endpoints here.\n'
        '* **CORS:** browser calls are allowed from origins on the instance\'s allow-list '
        '(e.g. `https://ritus-indexer.ispan.pl`). Do not send cookies; the `Authorization` '
        'header carries the identity.\n\n'
        '### Conventions\n\n'
        '* Records are identified by UUID. Numeric ids differ between instances and are '
        'not published, except in `rite-names` and `formulas`, where they are kept identical.\n'
        '* Lists page with `limit`/`offset`; fetch the next page with `offset=next_offset` '
        'until it is `null`.\n'
        '* Errors are JSON with a `detail` message. Validation failures add an `errors` '
        'list naming the row, field and value of every problem.\n'
        '* Data is published under **CC BY-NC 4.0**: free to reuse with attribution, '
        'for non-commercial purposes only. Every response carries a '
        '`Link: <…>; rel="license"` header, and read responses include a `rights` block '
        'with the required attribution and a ready-made citation.\n\n'
        'The *eCatalogus Public API v1 Guide* (PDF) has step-by-step walkthroughs.'
    ),
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SCHEMA_PATH_PREFIX': r'/api',
    'TAGS': [
        {'name': 'Public API v1', 'description': 'Interoperability endpoints for external systems.'},
        {'name': 'ETL', 'description': 'Machine-to-machine ETL synchronization between eCatalogus instances.'},
    ],
}

MIDDLEWARE = [
    'iommi.live_edit.Middleware',
    'django.middleware.security.SecurityMiddleware',
    # CorsMiddleware must run before CommonMiddleware: it answers the preflight
    # OPTIONS request itself, and CORS headers have to be present on every
    # response CommonMiddleware might generate. Placed after it, cross-origin
    # browser calls from partner sites fail at preflight.
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'iommi.sql_trace.Middleware',
    'iommi.profiling.Middleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'iommi.middleware',
]

ROOT_URLCONF = 'ecatalogus.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'indexerapp.context_processors.site_info',
            ],
        },
    },
]

WSGI_APPLICATION = 'ecatalogus.wsgi.application'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_L10N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'static_assets'
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOG_DIR = Path(text_env('DJANGO_LOG_DIR', 'LOG_DIR', default=str(BASE_DIR / 'logs')))
DJANGO_ERROR_LOG = Path(text_env('DJANGO_ERROR_LOG', 'ERROR_LOG_FILE', default=str(LOG_DIR / 'error.log')))
ETL_IMPORT_LOG = Path(text_env('ETL_IMPORT_LOG', default=str(LOG_DIR / 'etl_import.log')))

try:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass

MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
MEDIA_URL = '/media/'

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '%(asctime)s %(levelname)s %(name)s %(message)s',
        },
    },
    'handlers': {
        'django_error_file': {
            'level': 'WARNING',
            'class': 'logging.FileHandler',
            'filename': str(DJANGO_ERROR_LOG),
            'formatter': 'verbose',
        },
        'console': {
            'class': 'logging.StreamHandler',
        },
        'etl_import_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': str(ETL_IMPORT_LOG),
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console', 'django_error_file'],
        'level': 'WARNING',
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'django_error_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console', 'django_error_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.server': {
            'handlers': ['console', 'django_error_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.security.DisallowedHost': {
            'handlers': ['console', 'django_error_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'celery': {
            'handlers': ['console', 'django_error_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        # Kept off the console and out of error.log: rotates at 5 MB, 4 files max.
        'etlapp.import': {
            'handlers': ['etl_import_file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'unique-snowflake',
    }
}

# Rights and licensing of the exported data.
#
# Every public API response carries this, and a `Link: <url>; rel="license"`
# header, so a consumer can never end up holding the data without knowing the
# terms. Keys follow Dublin Core / schema.org naming so they map cleanly onto
# what other digital humanities systems already understand.
#
# Set DATA_LICENSE_* environment variables to override per deployment.
DATA_LICENSE = {
    # SPDX identifier — the machine-readable form other systems match on.
    'id': os.getenv('DATA_LICENSE_ID', 'CC-BY-NC-4.0'),
    'name': os.getenv(
        'DATA_LICENSE_NAME', 'Creative Commons Attribution-NonCommercial 4.0 International',
    ),
    'url': os.getenv('DATA_LICENSE_URL', 'https://creativecommons.org/licenses/by-nc/4.0/'),
    'copyright': os.getenv(
        'DATA_LICENSE_COPYRIGHT',
        'Copyright (c) 2024-2026 Instytut Sztuki Polskiej Akademii Nauk (PAN) '
        '- Polish Academy of Sciences.',
    ),
    'rights_holder': os.getenv(
        'DATA_LICENSE_RIGHTS_HOLDER',
        'Instytut Sztuki Polskiej Akademii Nauk (PAN)',
    ),
    'rights_holder_url': os.getenv('DATA_LICENSE_RIGHTS_HOLDER_URL', 'https://ispan.pl/'),
    # Attribution the reuser is required to reproduce. Kept separate from the
    # copyright line because CC BY-NC obliges display of the credit, not the notice.
    'required_statement': os.getenv(
        'DATA_LICENSE_REQUIRED_STATEMENT',
        'Data from eCatalogus, Instytut Sztuki Polskiej Akademii Nauk (PAN). '
        'Used under CC BY-NC 4.0; not for commercial use.',
    ),
}

# Licence of the controlled vocabularies (/api/v1/dictionaries/), kept apart from
# DATA_LICENSE, which covers the manuscript descriptions. Each key falls back to
# DATA_LICENSE; set DICTIONARY_LICENSE_* environment variables to override.
DICTIONARY_LICENSE = {
    'id': os.getenv('DICTIONARY_LICENSE_ID', DATA_LICENSE['id']),
    'name': os.getenv('DICTIONARY_LICENSE_NAME', DATA_LICENSE['name']),
    'url': os.getenv('DICTIONARY_LICENSE_URL', DATA_LICENSE['url']),
    'copyright': os.getenv('DICTIONARY_LICENSE_COPYRIGHT', DATA_LICENSE['copyright']),
    'rights_holder': os.getenv('DICTIONARY_LICENSE_RIGHTS_HOLDER', DATA_LICENSE['rights_holder']),
    'rights_holder_url': os.getenv(
        'DICTIONARY_LICENSE_RIGHTS_HOLDER_URL', DATA_LICENSE['rights_holder_url'],
    ),
    'required_statement': os.getenv(
        'DICTIONARY_LICENSE_REQUIRED_STATEMENT',
        'Controlled vocabularies from eCatalogus, Instytut Sztuki Polskiej Akademii Nauk (PAN). '
        'Used under CC BY-NC 4.0; not for commercial use.',
    ),
}

# Vocabularies that are not ours to license: slug -> licence replacing
# DICTIONARY_LICENSE in the payload and in the Link header. A 'citation' key
# replaces the generated recommended_citation.
DICTIONARY_LICENSES = {
    'melodies': {
        'id': 'CC-BY-NC-SA-4.0',
        'name': 'Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International',
        'url': 'https://creativecommons.org/licenses/by-nc-sa/4.0/',
        'copyright': 'Cantus Index. Volpiano font (c) fawe, courtesy of D. Hiley and the University of Regensburg.',
        'rights_holder': 'Cantus Index',
        'rights_holder_url': 'https://cantusindex.org',
        'required_statement': (
            'Melodies: Cantus Index, https://cantusindex.org/melodies-list. Licensed under CC BY-NC-SA 4.0. '
            'Volpiano font (c) fawe, courtesy of D. Hiley and the University of Regensburg.'
        ),
        'citation': (
            'Cantus Index. Melodies. https://cantusindex.org/melodies-list. Licensed under CC BY-NC-SA 4.0. '
            'Volpiano font (c) fawe, courtesy of D. Hiley and the University of Regensburg.'
        ),
    },
    # CC BY-NC-SA 4.0 may not be relicensed under our own terms.
    'chant-differentiae': {
        'id': 'CC-BY-NC-SA-4.0',
        'name': 'Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International',
        'url': 'https://creativecommons.org/licenses/by-nc-sa/4.0/',
        'copyright': 'Copyright (c) 2019 Rebecca Shaw.',
        'rights_holder': 'Rebecca Shaw',
        'rights_holder_url': 'https://differentiaedatabase.ca',
        'required_statement': (
            'Shaw, Rebecca. Differentiae Database. 2019. https://differentiaedatabase.ca. '
            'Licensed under CC BY-NC-SA 4.0.'
        ),
        'citation': (
            'Shaw, Rebecca. Differentiae Database. 2019. https://differentiaedatabase.ca. '
            'Licensed under CC BY-NC-SA 4.0.'
        ),
    },
}

# Site identity — override per instance
SITE_NAME = 'eCatalogus'
ETL_ROLE = 'undefined'
ETL_MASTER_URL = None
ETL_SLAVE_URLS = []
ETL_PEER_TOKENS = {}
ETL_API_TOKEN = os.getenv('ETL_API_TOKEN', '')
SITE_SUBTITLE = ''
ZOTERO_LIBRARY_TYPE = text_env('ZOTERO_LIBRARY_TYPE', 'ZOTERO_library_type', default='group') or 'group'
ZOTERO_LIBRARY_ID = text_env('ZOTERO_LIBRARY_ID', 'ZOTERO_library_id')
ZOTERO_API_KEY = text_env('ZOTERO_API_KEY', 'ZOTERO_api_key')
ZOTERO_BIBLIOGRAPHY_STYLE = text_env(
    'ZOTERO_BIBLIOGRAPHY_STYLE',
    'https://www.zotero.org/styles/pontifical-biblical-institute',
)

# AI assistant (indexerapp/ai_tools.py)
# 'ollama' runs the local model on this server: free, no API key, data stays
# on the machine. 'openai' is the older paid backend and needs a per-user key.
AI_ASSISTANT_BACKEND = text_env('AI_ASSISTANT_BACKEND', default='ollama')
AI_ASSISTANT_TIMEOUT = int(text_env('AI_ASSISTANT_TIMEOUT', default='900'))
AI_ASSISTANT_MAX_ITERATIONS = int(text_env('AI_ASSISTANT_MAX_ITERATIONS', default='15'))

# Anonymous use of the assistant. Off unless the instance enables it (instance registry key
# `assistant_anonymous` or env AI_ASSISTANT_ANONYMOUS=1, see instance_settings.py). Anonymous
# questions are stored under one service account (never able to log in), and at most
# AI_ASSISTANT_ANONYMOUS_MAX_PER_HOUR of them are accepted per hour in total, because each
# one costs CPU on the local model (or money with the OpenAI backend).
# Overridden per instance by apply_instance_settings (registry `public_read`).
PUBLIC_READ = False
AI_ASSISTANT_ANONYMOUS_USERNAME = text_env('AI_ASSISTANT_ANONYMOUS_USERNAME', default='anonymous_assistant')
AI_ASSISTANT_ANONYMOUS_MAX_PER_HOUR = int(text_env('AI_ASSISTANT_ANONYMOUS_MAX_PER_HOUR', default='30'))
# Extra text for the assistant's system prompt about this instance's data (instance registry
# key `assistant_prompt_notes`). Empty tables are left out of the prompt automatically.
AI_ASSISTANT_PROMPT_NOTES = ''

# Keep OLLAMA_MODEL identical to the OCR autofix tool on this server so Ollama
# holds a single copy of the weights in memory for both applications.
OLLAMA_HOST = text_env('OLLAMA_HOST', default='http://127.0.0.1:11434')
OLLAMA_MODEL = text_env('OLLAMA_MODEL', default='gemma4:e4b')
OLLAMA_REQUEST_TIMEOUT = int(text_env('OLLAMA_REQUEST_TIMEOUT', default='300'))
OLLAMA_TEMPERATURE = float(text_env('OLLAMA_TEMPERATURE', default='0.05'))

OPENAI_MODEL = text_env('OPENAI_MODEL', default='gpt-4o')

# Celery Configuration
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
