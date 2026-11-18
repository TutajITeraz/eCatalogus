"""CSV import for the "Data import" page (``/static/page.html?p=importer``).

One declarative description per importable table (:data:`TABLES`) drives
everything the importer needs, so the pieces cannot drift apart again:

* the server-side parser (:func:`run_import`),
* the downloadable CSV templates (``/import/template/<table>/``),
* the column reference and the file-type detection in the browser
  (``/import/spec/``).

An import is all-or-nothing: rows are written inside one transaction that is
rolled back when any row fails, and every problem found is reported (with its
row number) instead of only the first one.  ``dry_run`` runs the very same code
and always rolls back, which is what the "Check against the database" button
uses.

Values that refer to other tables (a rite, a function, a dating ...) are given
by name, as people write them in spreadsheets; a UUID or a legacy numeric id is
accepted as well.  Everything is stored through the ``*_uuid`` foreign keys.
"""

from __future__ import annotations

import csv
import io
import re
import uuid as uuid_lib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from .models import (
    Bibliography,
    ChantDifferentia,
    ChantMode,
    Clla,
    Content,
    ContentFunctions,
    Contributors,
    Day,
    EditionContent,
    Formulas,
    Genre,
    Layer,
    LiturgicalGenres,
    Manuscripts,
    ManuscriptMusicNotations,
    MassHour,
    Melody,
    MusicNotationNames,
    Places,
    Quires,
    RiteNames,
    ScriptNames,
    SeasonMonth,
    Sections,
    TimeReference,
    Week,
)

MAX_REPORTED_ERRORS = 200

PLACE_NAME_FIELDS = (
    'repository_today_eng', 'repository_today_local_language',
    'repository_historic_eng', 'repository_historic_latin',
    'city_today_eng', 'city_today_local_language',
)

TRUE_VALUES = {'yes', 'y', 'true', '1', 'tak'}
FALSE_VALUES = {'no', 'n', 'false', '0', 'nie'}


# --------------------------------------------------------------------------- spec

@dataclass(frozen=True)
class Col:
    """One CSV column.

    ``kind`` decides how the cell is read:
    text, int, decimal, float, bool, choice (model choices), ref (row in another
    table), uuid (the row's own UUID, update mode only) and a few special kinds
    handled by the importer itself (music_notation, edition_index, manuscript).
    """

    name: str
    kind: str = 'text'
    help: str = ''
    target: str | None = None          # model attribute; defaults to ``name``
    required: bool = False
    model: type | None = None          # for ref
    fields: tuple = ()                 # for ref: name fields matched case-insensitively
    allow_pk: bool = True              # for ref: accept a legacy numeric id
    aliases: tuple = ()
    example: str = ''


@dataclass(frozen=True)
class TableSpec:
    key: str
    label: str
    description: str
    model: type
    columns: tuple
    endpoint: str
    permission: str
    needs_manuscript: bool = False     # rows are attached to the manuscript chosen in the UI
    needs_contributor: bool = False    # rows are attributed to the contributor chosen in the UI
    contributor_target: str | None = None
    supports_update: bool = False      # "update existing rows by uuid"
    main_only: bool = False            # shared vocabulary, editable on the eCatalogus master only
    ignored: tuple = ()                # columns found in old files / exports, silently skipped

    def column(self, name):
        for col in self.columns:
            if col.name == name or name in col.aliases:
                return col
        return None


def _ref(name, model, fields, help, **kw):
    return Col(name, 'ref', help, model=model, fields=tuple(fields), **kw)


CONTENT = TableSpec(
    key='Content',
    label='Manuscript content',
    description='The items (rites, formulas, rubrics) of one manuscript, in manuscript order. '
                'Every row is attached to the manuscript you choose below.',
    model=Content,
    endpoint='content_import',
    permission='add_content',
    needs_manuscript=True,
    needs_contributor=True,
    contributor_target='data_contributor_uuid_id',
    supports_update=True,
    ignored=('id', 'manuscript_uuid', 'manuscript_id', 'contributor_id', 'entry_date', 'authors', 'data_contributor'),
    columns=(
        Col('uuid', 'uuid', 'Only for "update existing rows": the UUID of an existing row (as in a downloaded export). '
                            'Leave empty to add a new row.'),
        Col('sequence_in_ms', 'int', 'Position of the item in the manuscript (1, 2, 3 ...).', example='1'),
        Col('where_in_ms_from', 'text', 'Folio or page where the item starts, e.g. 1r, 12v or 34.', example='1v'),
        Col('where_in_ms_to', 'text', 'Folio or page where the item ends.', example='2r'),
        Col('digital_page_number', 'int', 'Number of the image in the digital copy showing where_in_ms_from. '
                                          'Can be filled in later with the "Digital page numbers" tool.', example='4'),
        Col('rubric_name_from_ms', 'text', 'Rubric as written in the manuscript.', example='In nativitate Domini'),
        Col('subrubric_name_from_ms', 'text', 'Sub-rubric as written in the manuscript.'),
        _ref('rubric_id', RiteNames, ['name'], 'Standardised rite: its name in the Rites index (or UUID / id).',
             target='rubric_uuid_id', example='Nativitas Domini'),
        Col('rubric_sequence_in_the_MS', 'int', 'Order of the rite within the manuscript.',
            target='rubric_sequence', aliases=('rubric_sequence',), example='1'),
        _ref('formula_id', Formulas, [], 'Formula from the Orations index: its id (as shown in the index) or UUID.',
             target='formula_uuid_id', example='2471'),
        Col('formula_text_from_ms', 'text', 'Text (incipit) as written in the manuscript.', target='formula_text',
            example='Deus qui hodiernam diem'),
        Col('similarity_by_user', 'choice', 'How the text relates to the edition: 0 = not in the editions, 0.5 = paraphrase, 1 = exact match.',
            example='1'),
        Col('original_or_added', 'choice', 'ORIGINAL or ADDED (later addition).', example='ORIGINAL'),
        _ref('function_id', ContentFunctions, ['name'], 'Function (e.g. Collecta) - name from the functions list.',
             target='function_uuid_id', example='Collecta'),
        _ref('subfunction_id', ContentFunctions, ['name'], 'Sub-function - name from the functions list.',
             target='subfunction_uuid_id'),
        _ref('liturgical_genre_id', LiturgicalGenres, ['title'], 'Liturgical genre - title from the genres list.',
             target='liturgical_genre_uuid_id', example='Sacramentary'),
        _ref('section_id', Sections, ['name'], 'Section (e.g. Temporal) - name from the sections list.',
             target='section_uuid_id', example='Temporal'),
        _ref('subsection_id', Sections, ['name'], 'Sub-section - name from the sections list.', target='subsection_uuid_id'),
        Col('music_notation_id', 'music_notation', 'Music notation name (e.g. "Gothic notation"). The notation is '
                                                   'added to the manuscript once and every row using it is linked to it.',
            target='music_notation_uuid_id'),
        _ref('quire_id', Quires, [], 'Quire of this manuscript: its UUID or id.', target='quire_uuid_id'),
        Col('edition_index', 'edition_index', 'Reference to an edition entry: "<bibliography shortname> c.<number>", '
                                              'optionally "/<subsequence>", e.g. "MR c.12/1".',
            target='edition_index_uuid_id', example='GrH c.12'),
        Col('edition_subindex', 'text', 'Further position within the edition entry.'),
        Col('biblical_reference', 'text', 'Biblical reference, e.g. Ps 109,1.'),
        Col('reference_to_other_items', 'text', 'Reference to other items in the manuscript.'),
        Col('comments', 'text', 'Free comment.'),
        _ref('layer', Layer, ['short_name', 'name'], 'Layer - short name.', target='layer_uuid_id'),
        _ref('mass_hour', MassHour, ['short_name', 'name'], 'Mass / hour - short name.', target='mass_hour_uuid_id'),
        _ref('genre', Genre, ['short_name', 'name'], 'Genre - short name.', target='genre_uuid_id'),
        _ref('season_month', SeasonMonth, ['short_name', 'name'], 'Season / month - short name.', target='season_month_uuid_id'),
        _ref('week', Week, ['short_name', 'name'], 'Week - short name.', target='week_uuid_id'),
        _ref('day', Day, ['short_name', 'name'], 'Day - short name.', target='day_uuid_id'),
        Col('proper_texts', 'bool', 'yes / no.'),
        Col('cantus_id', 'text', 'Cantus Index ID of a chant, e.g. 001234.'),
        _ref('chant_mode', ChantMode, ['short_name', 'name'], 'Mode of the chant - short name, e.g. 1, 2, 8.',
             target='chant_mode_uuid_id'),
        _ref('chant_differentia', ChantDifferentia, ['short_name'], 'Differentia ID, e.g. 118a.',
             target='chant_differentia_uuid_id'),
        Col('melody', 'text', 'Melody in Volpiano, stored as given.'),
        _ref('melody_id', Melody, ['melody_id'], 'Cantus melody ID, e.g. a00820m1.', target='melody_uuid_id', allow_pk=False),
    ),
)

MANUSCRIPTS = TableSpec(
    key='Manuscripts',
    label='Manuscripts',
    description='New manuscript records, one per row. Places, datings and scripts are given by their names.',
    model=Manuscripts,
    endpoint='manuscripts_import',
    permission='add_manuscripts',
    needs_contributor=True,
    contributor_target='data_contributor_uuid_id',
    ignored=('id', 'uuid', 'authors', 'data_contributor', 'contributor_id', 'entry_date', 'image'),
    columns=(
        Col('name', 'text', 'Name of the manuscript.', required=True, example='Missale Cracoviense'),
        Col('common_name', 'text', 'Common name.'),
        Col('rism_id', 'text', 'RISM siglum, e.g. PL-Kk 1.'),
        Col('foreign_id', 'text', 'ID in another catalogue, e.g. Manuscripta.pl: EXPL 599.'),
        Col('shelf_mark', 'text', 'Shelf mark.', example='MS 12'),
        Col('usuarium_shelfmark', 'text', 'Shelf mark as used by Usuarium.'),
        _ref('contemporary_repository_place', Places, PLACE_NAME_FIELDS,
             'Current repository - name of a place from the Places list.', target='contemporary_repository_place_uuid_id'),
        _ref('dating', TimeReference, ['time_description'], 'Dating, e.g. "XII 3/4" - from the Time references list.',
             target='dating_uuid_id', example='XV in'),
        Col('dating_comment', 'text', 'Comment on the dating.'),
        _ref('place_of_origin', Places, PLACE_NAME_FIELDS, 'Place of origin - name of a place from the Places list.',
             target='place_of_origin_uuid_id'),
        Col('place_of_origin_unsure', 'bool', 'yes if the place of origin is uncertain.'),
        Col('place_of_origin_comment', 'text', 'Comment on the place of origin.'),
        Col('liturgical_genre_comment', 'text', 'Comment on the liturgical genre.'),
        _ref('main_script', ScriptNames, ['name'], 'Main script - name from the scripts list.', target='main_script_uuid_id'),
        Col('how_many_columns_mostly', 'int', 'Number of columns.'),
        Col('lines_per_page_usually', 'int', 'Lines per page.'),
        Col('how_many_quires', 'int', 'Number of quires.'),
        Col('quires_comment', 'text', 'Comment on the quires.'),
        Col('foliation_or_pagination', 'choice', 'FOLIATION or PAGINATION.', example='FOLIATION'),
        Col('decorated', 'bool', 'yes / no.'),
        Col('decoration_comments', 'text', 'Comment on the decoration.'),
        Col('music_notation', 'bool', 'yes / no.'),
        Col('music_notation_comments', 'text', 'Comment on the music notation.'),
        _ref('binding_date', TimeReference, ['time_description'], 'Dating of the binding - from the Time references list.',
             target='binding_date_uuid_id'),
        _ref('binding_place', Places, PLACE_NAME_FIELDS, 'Place of binding - name of a place from the Places list.',
             target='binding_place_uuid_id'),
        Col('binding_place_unsure', 'bool', 'yes if the place of binding is uncertain.'),
        Col('links', 'text', 'Links.'),
        Col('iiif_manifest_url', 'text', 'IIIF manifest URL of the digital copy.'),
        Col('pdf_url', 'text', 'URL of a PDF of the digital copy.'),
        Col('additional_url', 'text', 'Additional URL.'),
        Col('form_of_an_item', 'choice', 'C (codex), F (fragment), P (palimpsest) or L (lost item).', example='C'),
        Col('connected_ms', 'text', 'Connected manuscript.'),
        Col('where_in_connected_ms', 'text', 'Where in the connected manuscript.'),
        Col('general_comment', 'text', 'General comment.'),
        Col('display_as_main', 'bool', 'yes to list it among the main manuscripts.'),
    ),
)

BIBLIOGRAPHY = TableSpec(
    key='Bibliography',
    label='Bibliography',
    description='Bibliography entries. For entries kept in Zotero use the Zotero importer instead - '
                'it also links them to a manuscript.',
    model=Bibliography,
    endpoint='bibliography_import',
    permission='add_bibliography',
    ignored=('id', 'uuid', 'version', 'entry_date'),
    columns=(
        Col('title', 'text', 'Title.', required=True),
        Col('author', 'text', 'Author(s).'),
        Col('shortname', 'text', 'Short name used in edition references (max. 5 characters).', example='GrH'),
        Col('year', 'int', 'Year of publication.'),
        Col('zotero_id', 'text', 'Zotero item key.'),
        Col('hierarchy', 'int', 'Position in the hierarchy (0 = most important).'),
    ),
)

EDITION_CONTENT = TableSpec(
    key='EditionContent',
    label='Edition content',
    description='Entries of printed editions, referred to from manuscript content by "edition_index".',
    model=EditionContent,
    endpoint='editioncontent_import',
    permission='add_editioncontent',
    needs_contributor=True,
    contributor_target='data_contributor_uuid_id',
    main_only=True,
    ignored=('id', 'uuid', 'authors', 'data_contributor', 'contributor_id', 'entry_date'),
    columns=(
        _ref('bibliography_id', Bibliography, ['shortname'], 'Edition: bibliography shortname, UUID or id.',
             target='bibliography_uuid_id', required=True, example='GrH'),
        _ref('formula_id', Formulas, [], 'Formula: id or UUID.', target='formula_uuid_id'),
        _ref('rubric_name_standarized', RiteNames, ['name'], 'Standardised rite name.', target='rubric_name_standarized_uuid_id'),
        Col('feast_rubric_sequence', 'decimal', 'Number of the entry in the edition (one decimal place allowed).', example='12'),
        Col('subsequence', 'int', 'Sub-number.'),
        Col('page', 'int', 'Page in the edition.'),
        _ref('function', ContentFunctions, ['name'], 'Function name.', target='function_uuid_id'),
        _ref('subfunction', ContentFunctions, ['name'], 'Sub-function name.', target='subfunction_uuid_id'),
    ),
)

FORMULAS = TableSpec(
    key='Formulas',
    label='Formulas',
    description='The Orations index (shared vocabulary).',
    model=Formulas,
    endpoint='formulas_import',
    permission='add_formulas',
    main_only=True,
    ignored=('uuid', 'entry_date', 'tradition'),
    columns=(
        Col('id', 'int', 'Numeric id to give the new formula (optional).'),
        Col('co_no', 'text', 'Corpus Orationum number.', required=True, example='978'),
        Col('text', 'text', 'Text of the formula.'),
        Col('translation_en', 'text', 'English translation.'),
        Col('translation_pl', 'text', 'Polish translation.'),
    ),
)

RITE_NAMES = TableSpec(
    key='RiteNames',
    label='Rite names',
    description='The Rites index (shared vocabulary).',
    model=RiteNames,
    endpoint='ritenames_import',
    permission='add_ritenames',
    main_only=True,
    ignored=('id', 'uuid', 'entry_date'),
    columns=(
        Col('name', 'text', 'Latin name (unique).', required=True, example='Spiritus Sanctus'),
        Col('english_translation', 'text', 'English translation.', example='Holy Spirit'),
        _ref('section', Sections, ['name'], 'Section name.', target='section_uuid_id', example='Sanctoral'),
        Col('votive', 'bool', 'yes / no.'),
        Col('cantus_feast_code', 'text', 'Cantus Index feast code.'),
    ),
)

TIME_REFERENCE = TableSpec(
    key='TimeReference',
    label='Time references',
    description='Datings such as "XII 3/4" with their century and year range (shared vocabulary).',
    model=TimeReference,
    endpoint='timereference_import',
    permission='add_timereference',
    main_only=True,
    ignored=('id', 'uuid', 'entry_date'),
    columns=(
        Col('time_description', 'text', 'The dating as written, e.g. "VI med".', required=True, example='VI med'),
        Col('century_from', 'int', 'First century.', required=True, example='6'),
        Col('century_to', 'int', 'Last century.', required=True, example='6'),
        Col('year_from', 'int', 'First year.', required=True, example='535'),
        Col('year_to', 'int', 'Last year.', required=True, example='565'),
    ),
)

PLACES = TableSpec(
    key='Places',
    label='Places',
    description='Places, repositories and institutions (shared vocabulary).',
    model=Places,
    endpoint='places_import',
    permission='add_places',
    main_only=True,
    ignored=('id', 'uuid', 'entry_date'),
    columns=(
        Col('longitude', 'float', 'Longitude (-180 to 180).'),
        Col('latitude', 'float', 'Latitude (-90 to 90).'),
        Col('place_type', 'choice', 'library, center, scriptory, multiple, current repository, '
                                    'historical institution, region, city or diocese.'),
    ) + tuple(
        Col(f'{part}_{period}_{lang}', 'text', '')
        for period, langs in (('today', ('eng', 'local_language')), ('historic', ('eng', 'local_language', 'latin')))
        for lang in langs
        for part in ('country', 'region', 'city', 'repository')
    ),
)

CLLA = TableSpec(
    key='Clla',
    label='CLLA entries',
    description='Entries of Codices Liturgici Latini Antiquiores, each linked to a manuscript by its UUID.',
    model=Clla,
    endpoint='clla_import',
    permission='add_clla',
    ignored=('id', 'uuid', 'entry_date', 'authors', 'data_contributor'),
    columns=(
        Col('manuscript_uuid', 'manuscript', 'UUID of the manuscript (shown on the manuscript page).', required=True,
            target='manuscript_uuid_id'),
        Col('clla_no', 'text', 'CLLA number.', example='1'),
        Col('liturgical_genre', 'text', 'Liturgical genre.'),
        _ref('dating', TimeReference, ['time_description'], 'Dating - from the Time references list.', target='dating_uuid_id'),
        Col('dating_comment', 'text', 'Comment on the dating.'),
        Col('provenance', 'text', 'Provenance.'),
        Col('provenance_comment', 'text', 'Comment on the provenance.'),
        Col('comment', 'text', 'Comment.'),
    ),
)

TABLES = {spec.key: spec for spec in (
    CONTENT, MANUSCRIPTS, BIBLIOGRAPHY, CLLA, EDITION_CONTENT, FORMULAS, RITE_NAMES, TIME_REFERENCE, PLACES,
)}


def spec_payload(main_writes_allowed):
    """JSON description of every table for the browser."""
    tables = []
    for spec in TABLES.values():
        columns = []
        for col in spec.columns:
            model_field = _model_field(spec.model, col)
            entry = {
                'name': col.name,
                'kind': col.kind,
                'help': col.help,
                'required': col.required,
                'aliases': list(col.aliases),
                'example': col.example,
            }
            if col.kind == 'choice' and model_field is not None and model_field.choices:
                entry['choices'] = [str(value) for value, _label in model_field.choices]
            if col.kind == 'ref' and col.model is not None:
                entry['lookup'] = col.model.__name__
            max_length = getattr(model_field, 'max_length', None) if col.kind == 'text' else None
            if max_length:
                entry['max_length'] = max_length
            columns.append(entry)
        tables.append({
            'key': spec.key,
            'label': spec.label,
            'description': spec.description,
            'needs_manuscript': spec.needs_manuscript,
            'needs_contributor': spec.needs_contributor,
            'supports_update': spec.supports_update,
            'main_only': spec.main_only,
            'writable_here': main_writes_allowed or not spec.main_only,
            'columns': columns,
            'ignored': list(spec.ignored),
        })
    return {'tables': tables}


def template_csv(spec):
    buffer = io.StringIO()
    csv.writer(buffer).writerow([col.name for col in spec.columns])
    return buffer.getvalue()


# --------------------------------------------------------------------------- engine

class ImportFailed(Exception):
    def __init__(self, errors):
        super().__init__(errors[0] if errors else 'import failed')
        self.errors = errors


def _model_field(model, col):
    if col.kind in ('ref', 'music_notation', 'edition_index', 'manuscript'):
        target = (col.target or col.name)
        name = target[:-3] if target.endswith('_id') else target
    else:
        name = col.target or col.name
    try:
        return model._meta.get_field(name)
    except Exception:
        return None


def _blank(value):
    return value is None or (isinstance(value, str) and value.strip() == '')


def _parse_uuid(text):
    try:
        return uuid_lib.UUID(str(text).strip())
    except (ValueError, AttributeError, TypeError):
        return None


EDITION_INDEX_RE = re.compile(r'^\s*(?P<short>.+?)\s+c\.\s*(?P<seq>[0-9]+(?:\.[0-9]+)?)(?:\s*/\s*(?P<sub>[0-9]+))?(?:\s+p\.\s*\d+)?\s*$')


class _Run:
    """State of one import: lookup cache and collected errors."""

    def __init__(self, spec):
        self.spec = spec
        self.errors = []
        self._cache = {}

    def error(self, row_no, column, message):
        prefix = f'row {row_no}' + (f', column "{column}"' if column else '')
        if len(self.errors) < MAX_REPORTED_ERRORS:
            self.errors.append(f'{prefix}: {message}')

    def find(self, model, value, fields=(), allow_pk=True):
        text = str(value).strip()
        key = (model, fields, allow_pk, text.lower())
        if key in self._cache:
            return self._cache[key]

        obj = None
        parsed = _parse_uuid(text)
        if parsed is not None:
            obj = model.objects.filter(uuid=parsed).first()
        if obj is None and allow_pk and text.isdigit():
            obj = model.objects.filter(pk=int(text)).first()
        for field_name in fields:
            if obj is not None:
                break
            obj = model.objects.filter(**{f'{field_name}__iexact': text}).order_by('pk').first()

        self._cache[key] = obj
        return obj

    # -- readers: return (ok, value)

    def read(self, row_no, col, raw, context):
        model_field = _model_field(self.spec.model, col)
        if _blank(raw):
            if col.required:
                self.error(row_no, col.name, 'a value is required')
                return False, None
            if col.kind == 'text' and model_field is not None and not model_field.null:
                return True, ''
            return True, None

        text = str(raw).strip()
        kind = col.kind

        if kind == 'text':
            max_length = getattr(model_field, 'max_length', None)
            if max_length and len(text) > max_length:
                self.error(row_no, col.name, f'too long ({len(text)} characters, at most {max_length} allowed)')
                return False, None
            return True, text

        if kind == 'int':
            if not re.fullmatch(r'-?\d+', text):
                self.error(row_no, col.name, f'"{text}" is not a whole number')
                return False, None
            number = int(text)
            if number < 0 and model_field is not None and model_field.get_internal_type().startswith('Positive'):
                self.error(row_no, col.name, f'"{text}" must not be negative')
                return False, None
            return True, number

        if kind == 'decimal':
            try:
                return True, Decimal(text.replace(',', '.'))
            except InvalidOperation:
                self.error(row_no, col.name, f'"{text}" is not a number')
                return False, None

        if kind == 'float':
            try:
                return True, float(text.replace(',', '.'))
            except ValueError:
                self.error(row_no, col.name, f'"{text}" is not a number')
                return False, None

        if kind == 'bool':
            lowered = text.lower()
            if lowered in TRUE_VALUES:
                return True, True
            if lowered in FALSE_VALUES:
                return True, False
            self.error(row_no, col.name, f'"{text}" - use yes or no')
            return False, None

        if kind == 'choice':
            choices = [str(value) for value, _label in (model_field.choices or [])]
            for value, label in (model_field.choices or []):
                if text.lower() in (str(value).lower(), str(label).lower()):
                    return True, value
            self.error(row_no, col.name, f'"{text}" is not allowed; use one of: {", ".join(choices)}')
            return False, None

        if kind == 'uuid':
            parsed = _parse_uuid(text)
            if parsed is None:
                self.error(row_no, col.name, f'"{text}" is not a UUID')
                return False, None
            return True, parsed

        if kind == 'ref':
            obj = self.find(col.model, text, col.fields, col.allow_pk)
            if obj is None:
                self.error(row_no, col.name, f'"{text}" not found in {col.model.__name__}')
                return False, None
            return True, obj.uuid

        if kind == 'manuscript':
            obj = self.find(Manuscripts, text, (), allow_pk=False)
            if obj is None:
                self.error(row_no, col.name, f'could not resolve manuscript "{text}" (a manuscript UUID is expected)')
                return False, None
            return True, obj.uuid

        if kind == 'edition_index':
            parsed = _parse_uuid(text)
            if parsed is not None:
                obj = EditionContent.objects.filter(uuid=parsed).first()
            else:
                match = EDITION_INDEX_RE.match(text)
                if not match:
                    self.error(row_no, col.name, f'"{text}" - expected "<shortname> c.<number>", e.g. "GrH c.12"')
                    return False, None
                queryset = EditionContent.objects.filter(
                    bibliography_uuid__shortname__iexact=match['short'],
                    feast_rubric_sequence=Decimal(match['seq']),
                )
                if match['sub']:
                    queryset = queryset.filter(subsequence=int(match['sub']))
                obj = queryset.order_by('subsequence', 'pk').first()
            if obj is None:
                self.error(row_no, col.name, f'"{text}" not found in EditionContent')
                return False, None
            return True, obj.uuid

        if kind == 'music_notation':
            return self._music_notation(row_no, col, text, context)

        raise ValueError(f'unknown column kind {kind}')

    def _music_notation(self, row_no, col, text, context):
        manuscript = context.get('manuscript')
        existing = ManuscriptMusicNotations.objects.filter(uuid=_parse_uuid(text)).first() if _parse_uuid(text) else None
        if existing is not None:
            return True, existing.uuid

        name = self.find(MusicNotationNames, text, ('name',))
        if name is None:
            self.error(row_no, col.name, f'"{text}" not found in MusicNotationNames')
            return False, None
        if manuscript is None:
            return False, None

        key = ('ms-notation', manuscript.uuid, name.uuid)
        if key not in self._cache:
            notation = ManuscriptMusicNotations.objects.filter(
                manuscript_uuid=manuscript.uuid, music_notation_name_uuid=name.uuid,
            ).order_by('pk').first()
            if notation is None:
                notation = ManuscriptMusicNotations.objects.create(
                    manuscript_uuid_id=manuscript.uuid,
                    music_notation_name_uuid_id=name.uuid,
                    where_in_ms_from=context['row'].get('where_in_ms_from') or '',
                    where_in_ms_to=context['row'].get('where_in_ms_to') or '',
                    sequence_in_ms=0,
                    data_contributor_uuid_id=context.get('contributor_uuid'),
                )
            self._cache[key] = notation
        return True, self._cache[key].uuid


def _normalise_row(row):
    return {str(key).strip().lstrip('﻿'): value for key, value in row.items() if key not in (None, '')}


def run_import(spec, rows, *, manuscript_selector=None, contributor_selector=None, use_uuids=False, dry_run=False):
    """Import ``rows`` (list of dicts keyed by column name) into ``spec.model``.

    Returns ``{'created': n, 'updated': m, 'rows': total}``; raises
    :class:`ImportFailed` with every problem found.  Nothing is written when
    anything fails or when ``dry_run`` is set.
    """
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ImportFailed(['expected a list of rows'])
    if not rows:
        raise ImportFailed(['the file contains no rows'])

    run = _Run(spec)
    rows = [_normalise_row(row) for row in rows]

    contributor_uuid = None
    if spec.needs_contributor and not _blank(contributor_selector):
        contributor = run.find(Contributors, contributor_selector)
        if contributor is None:
            raise ImportFailed([f'contributor "{contributor_selector}" not found'])
        contributor_uuid = contributor.uuid
    elif spec.needs_contributor:
        # Legacy payloads carry the contributor on every row.
        legacy = next((row.get('contributor_id') for row in rows if not _blank(row.get('contributor_id'))), None)
        if legacy is not None:
            contributor = run.find(Contributors, legacy)
            contributor_uuid = contributor.uuid if contributor else None

    manuscript = None
    if spec.needs_manuscript:
        selector = manuscript_selector
        if _blank(selector):
            selector = next((row.get('manuscript_uuid') for row in rows if not _blank(row.get('manuscript_uuid'))), None)
        if _blank(selector):
            legacy = next((row.get('manuscript_id') for row in rows if not _blank(row.get('manuscript_id'))), '')
            raise ImportFailed([f'could not resolve manuscript selector "{legacy}" - choose the manuscript'])
        manuscript = run.find(Manuscripts, selector, (), allow_pk=False)
        if manuscript is None:
            raise ImportFailed([f'could not resolve manuscript selector "{selector}"'])

    known = {name for col in spec.columns for name in (col.name, *col.aliases)}
    created = updated = 0

    with transaction.atomic():
        for index, row in enumerate(rows, start=1):
            context = {'row': row, 'manuscript': manuscript, 'contributor_uuid': contributor_uuid}
            values = {}
            row_ok = True
            own_uuid = None

            for col in spec.columns:
                present = [name for name in (col.name, *col.aliases) if name in row]
                if not present:
                    if col.required:
                        run.error(index, col.name, 'the column is missing')
                        row_ok = False
                    continue
                ok, value = run.read(index, col, row[present[0]], context)
                if not ok:
                    row_ok = False
                    continue
                if col.kind == 'uuid':
                    own_uuid = value
                    continue
                values[col.target or col.name] = value

            if not row_ok:
                continue

            if manuscript is not None:
                values['manuscript_uuid_id'] = manuscript.uuid
            if spec.contributor_target and contributor_uuid is not None:
                values[spec.contributor_target] = contributor_uuid

            instance = None
            if spec.supports_update and use_uuids and own_uuid is not None:
                instance = spec.model.objects.filter(uuid=own_uuid).first()
                if instance is not None and manuscript is not None and instance.manuscript_uuid_id != manuscript.uuid:
                    run.error(index, 'uuid', f'{own_uuid} belongs to another manuscript')
                    continue

            try:
                with transaction.atomic():
                    if instance is not None:
                        for attname, value in values.items():
                            setattr(instance, attname, value)
                        instance.save()
                        updated += 1
                    else:
                        if spec.supports_update and use_uuids and own_uuid is not None:
                            values['uuid'] = own_uuid
                        spec.model(**values).save()
                        created += 1
            except (IntegrityError, ValueError, TypeError) as exc:
                run.error(index, None, f'could not be saved: {exc}')

        if run.errors:
            transaction.set_rollback(True)
            raise ImportFailed(run.errors)
        if dry_run:
            transaction.set_rollback(True)

    unknown = sorted({key for row in rows for key in row} - known - set(spec.ignored))
    return {'created': created, 'updated': updated, 'rows': len(rows), 'ignored_columns': unknown}
