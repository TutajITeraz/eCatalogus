"""The sidebar filters of every admin change list, table by table.

Built from the factories in :mod:`indexerapp.admin_filters`; applied to the
registered ModelAdmins by ``indexerapp.admin`` (see ``_install_filters``).

Conventions used throughout:

* every table can be filtered by ``ID`` (a list such as ``12, 40-45``),
* a column pointing to a vocabulary is a select2 box with search,
* a number is a min / max range, a dating is a range of centuries and of years
  that the dating has to overlap,
* booleans and fields with choices are links,
* free-text columns are left to the search box unless they are short codes
  worth a filter of their own (shelf mark, CLLA no., Cantus ID ...).

The Manuscripts list carries every filter of the public manuscripts page
(``/static/page.html?p=manuscripts``), grouped by the same headings.
"""

from django.contrib.admin import AllValuesFieldListFilter, DateFieldListFilter, RelatedOnlyFieldListFilter
from django.db.models import Q

from .admin_filters import (
    bool_filter,
    choice_filter,
    count_filter,
    dating_filter,
    dating_filters,
    field_filters,
    has_related_filter,
    id_filter,
    lookup_filter,
    presence_filter,
    range_filter,
    text_filter,
)
from .models import *  # noqa: F401,F403 - every model is filtered somewhere below


def _choices(model, field):
    return model._meta.get_field(field).choices


def _entry_date():
    return [('entry_date', DateFieldListFilter)]


def _contributor():
    return lookup_filter('data_contributor_uuid', Contributors, 'Data contributor')


def _manuscript():
    return lookup_filter('manuscript_uuid', Manuscripts, 'Manuscript')


def _folio_filters():
    """For the per-manuscript tables with a "where in MS" span."""
    return [
        text_filter(['where_in_ms_from', 'where_in_ms_to'], 'Where in MS (folio / page)', slug='where'),
        range_filter('digital_page_number', 'Digital page number'),
        presence_filter('Digital page number filled in', Q(digital_page_number__isnull=False), slug='has_dpn'),
    ]


def _name_vocabulary(*extra, used=()):
    """ID + 'used in' presence filters for a small vocabulary named by ``name``."""
    filters = [id_filter(), text_filter('name', 'Name')]
    for relation, title in used:
        filters.append(has_related_filter(relation, title))
    return filters + list(extra)


# --------------------------------------------------------------------------- manuscripts

MANUSCRIPTS = [
    id_filter(),
    # Main info
    text_filter(['name', 'common_name'], 'Name'),
    text_filter(['foreign_id', 'rism_id'], 'Foreign ID / RISM'),
    text_filter('doi', 'DOI'),
    presence_filter('Has DOI', Q(doi__gt=''), slug='has_doi'),
    lookup_filter('ms_projects__project_uuid', Projects, 'Source project'),
    lookup_filter('ms_genres__genre_uuid', LiturgicalGenres, 'Liturgical genre'),
    lookup_filter('contemporary_repository_place_uuid', Places, 'Contemporary repository'),
    text_filter(['contemporary_repository_place_uuid__city_today_eng',
                 'contemporary_repository_place_uuid__city_today_local_language'], 'Repository city', slug='repo_city'),
    text_filter(['shelf_mark', 'usuarium_shelfmark'], 'Shelf mark'),
    lookup_filter('place_of_origin_uuid', Places, 'Place of origin'),
    bool_filter('place_of_origin_unsure', 'Place of origin unsure'),
    lookup_filter('ms_provenance__place_uuid', Places, 'Provenance place'),
    text_filter(['ms_provenance__place_uuid__country_today_eng',
                 'ms_provenance__place_uuid__country_today_local_language'], 'Provenance country', slug='prov_country'),
    choice_filter('form_of_an_item', 'Form of an item', _choices(Manuscripts, 'form_of_an_item')),
    lookup_filter('dating_uuid', TimeReference, 'Dating (exact)'),
    *dating_filters('dating_uuid', 'Dating'),
    bool_filter('decorated', 'Decoration'),
    bool_filter('music_notation', 'Music notation'),
    presence_filter('Digitised', Q(iiif_manifest_url__gt='') | Q(pdf_url__gt='') | Q(links__gt=''), slug='digitised'),
    presence_filter('IIIF manifest', Q(iiif_manifest_url__gt=''), slug='iiif'),
    presence_filter('Gallery images', Q(images__isnull=False), slug='gallery'),
    bool_filter('display_as_main', 'Main manuscript (not derivative)'),
    choice_filter('sync_status', 'Sync status', _choices(Manuscripts, 'sync_status')),
    _contributor(),
    count_filter('ms_content', 'Number of content items'),
    # CLLA
    text_filter('ms_clla__clla_no', 'CLLA: number', slug='clla_no'),
    text_filter('ms_clla__liturgical_genre', 'CLLA: liturgical genre', slug='clla_genre'),
    text_filter('ms_clla__provenance', 'CLLA: provenance', slug='clla_provenance'),
    *dating_filters('ms_clla__dating_uuid', 'CLLA: dating'),
    # Codicology
    range_filter('how_many_quires', 'Codicology: number of quires'),
    choice_filter('ms_quires__type_of_the_quire', 'Codicology: type of quire', _choices(Quires, 'type_of_the_quire'),
                  slug='quire_type'),
    choice_filter('foliation_or_pagination', 'Codicology: foliation / pagination', _choices(Manuscripts, 'foliation_or_pagination')),
    range_filter('ms_codicology__number_of_parchment_folios', 'Codicology: parchment folios', slug='parchment_folios'),
    presence_filter('Codicology: paper leaves', Q(ms_codicology__number_of_paper_leaves__gt=0), slug='paper_leaves'),
    range_filter('ms_codicology__parchment_thickness_min', 'Codicology: parchment thickness', slug='parchment_thickness',
                 lower_path='ms_codicology__parchment_thickness_min', upper_path='ms_codicology__parchment_thickness_max',
                 step='any', integer=False),
    lookup_filter('ms_codicology__parchment_colour_uuid', Colours, 'Codicology: parchment colour'),
    range_filter('ms_codicology__page_size_max_width', 'Codicology: page width', slug='page_w'),
    range_filter('ms_codicology__page_size_max_height', 'Codicology: page height', slug='page_h'),
    bool_filter('ms_codicology__watermarks', 'Codicology: watermarks', slug='watermarks'),
    lookup_filter('ms_watermarks__watermark_uuid', Watermarks, 'Codicology: watermark'),
    # Palaeography
    lookup_filter('ms_hands__script_name_uuid', ScriptNames, 'Palaeography: script of a hand'),
    count_filter('ms_hands', 'Palaeography: number of main-text hands', slug='n_main_hands',
                 condition=Q(ms_hands__is_main_text=True)),
    bool_filter('ms_hands__is_main_text', 'Palaeography: a hand writes the main text', slug='main_text_hand'),
    presence_filter('Palaeography: identified hand', Q(ms_hands__hand_uuid__is_identified=True), slug='identified_hand'),
    lookup_filter('ms_hands__hand_uuid', Hands, 'Palaeography: hand'),
    lookup_filter('main_script_uuid', ScriptNames, 'Palaeography: main script'),
    # Layout
    range_filter('how_many_columns_mostly', 'Layout: number of columns'),
    range_filter('lines_per_page_usually', 'Layout: lines per page'),
    range_filter('ms_layouts__written_space_height_max', 'Layout: written space height', slug='ws_h'),
    range_filter('ms_layouts__written_space_width_max', 'Layout: written space width', slug='ws_w'),
    choice_filter('ms_layouts__ruling_method', 'Layout: ruling method', _choices(Layouts, 'ruling_method'), slug='ruling'),
    bool_filter('ms_layouts__written_above_the_top_line', 'Layout: written above the top line', slug='above_top'),
    choice_filter('ms_layouts__pricking', 'Layout: pricking', _choices(Layouts, 'pricking'), slug='pricking'),
    text_filter('ms_layouts__distance_between_horizontal_ruling', 'Layout: horizontal ruling distance', slug='ruling_h'),
    text_filter('ms_layouts__distance_between_vertical_ruling', 'Layout: vertical ruling distance', slug='ruling_v'),
    # Binding
    *dating_filters('binding_date_uuid', 'Binding: date'),
    lookup_filter('binding_place_uuid', Places, 'Binding: place'),
    lookup_filter('ms_binding__place_of_origin_uuid', Places, 'Binding: place of origin'),
    lookup_filter('ms_binding__type_of_binding_uuid', BindingTypes, 'Binding: type'),
    lookup_filter('ms_binding__style_of_binding_uuid', BindingStyles, 'Binding: style'),
    lookup_filter('ms_binding_materials__material_uuid', BindingMaterials, 'Binding: material'),
    has_related_filter('ms_binding_decorations', 'Binding: decorated'),
    lookup_filter('ms_binding_decorations__decoration_uuid', BindingDecorationTypes, 'Binding: decoration'),
    lookup_filter('ms_binding_components__component_uuid', BindingComponents, 'Binding: components'),
    choice_filter('ms_binding__category', 'Binding: category', _choices(Binding, 'category'), slug='binding_category'),
    range_filter('ms_binding__max_height', 'Binding: height', slug='binding_h'),
    range_filter('ms_binding__max_width', 'Binding: width', slug='binding_w'),
    range_filter('ms_binding__block_max', 'Binding: block size', slug='binding_block'),
    # Condition
    choice_filter('ms_condition__damage', 'Condition: damage', _choices(Condition, 'damage'), slug='damage'),
    *[bool_filter(f'ms_condition__{name}', f'Condition: {name.replace("_", " ")}', slug=f'cond_{name}') for name in (
        'parchment_shrinkage', 'illegible_text', 'ink_corrosion', 'copper_corrosion',
        'powdering_or_cracking_paint_layer', 'conservation', 'darkening', 'water_staining', 'historic_repairs')],
    # Content
    lookup_filter('ms_content__formula_uuid', Formulas, 'Content: formula'),
    lookup_filter('ms_content__rubric_uuid', RiteNames, 'Content: rite'),
    text_filter('ms_content__formula_text', 'Content: formula text from MS', slug='content_formula_text'),
    text_filter('ms_content__rubric_name_from_ms', 'Content: rubric from MS', slug='content_rubric'),
    lookup_filter('ms_content__formula_uuid__tradition', Traditions, 'Content: tradition of a formula'),
    # Music notation
    lookup_filter('ms_music_notation__music_notation_name_uuid', MusicNotationNames, 'Music: notation'),
    range_filter('ms_music_notation__number_of_lines', 'Music: number of lines', slug='music_lines'),
    bool_filter('ms_music_notation__original', 'Music: original', slug='music_original'),
    bool_filter('ms_music_notation__on_lines', 'Music: on lines', slug='music_on_lines'),
    bool_filter('ms_music_notation__music_custos', 'Music: custos', slug='music_custos'),
    # Decoration
    lookup_filter('ms_decorations__decoration_type_uuid', DecorationTypes, 'Decoration: type'),
    lookup_filter('ms_decorations__decoration_subtype_uuid', DecorationTypes, 'Decoration: subtype'),
    choice_filter('ms_decorations__location_on_the_page', 'Decoration: location on the page',
                  _choices(Decoration, 'location_on_the_page'), slug='deco_location'),
    lookup_filter('ms_decorations__technique_uuid', DecorationTechniques, 'Decoration: technique'),
    text_filter('ms_decorations__ornamented_text', 'Decoration: ornamented text', slug='deco_text'),
    lookup_filter('ms_decorations__decoration_subjects__subject_uuid', Subjects, 'Decoration: subject'),
    choice_filter('ms_decorations__monochrome_or_colour', 'Decoration: monochrome or colour',
                  _choices(Decoration, 'monochrome_or_colour'), slug='deco_colour_kind'),
    lookup_filter('ms_decorations__decoration_colours__colour_uuid', Colours, 'Decoration: colour'),
    lookup_filter('ms_decorations__decoration_characteristics__characteristics_uuid', Characteristics,
                  'Decoration: characteristics'),
    choice_filter('ms_decorations__original_or_added', 'Decoration: original or added',
                  _choices(Decoration, 'original_or_added'), slug='deco_original'),
    *dating_filters('ms_decorations__date_of_the_addition_uuid', 'Decoration: date of the addition'),
    choice_filter('ms_decorations__size_characteristic', 'Decoration: size', _choices(Decoration, 'size_characteristic'),
                  slug='deco_size'),
    range_filter('ms_decorations__size_height_min', 'Decoration: height', slug='deco_h',
                 lower_path='ms_decorations__size_height_min', upper_path='ms_decorations__size_height_max'),
    range_filter('ms_decorations__size_width_min', 'Decoration: width', slug='deco_w',
                 lower_path='ms_decorations__size_width_min', upper_path='ms_decorations__size_width_max'),
    # Bibliography
    lookup_filter('ms_bibliography__bibliography_uuid', Bibliography, 'Bibliography: title'),
    text_filter('ms_bibliography__bibliography_uuid__author', 'Bibliography: author', slug='bib_author'),
]


# --------------------------------------------------------------------------- content & editions

CONTENT = [
    id_filter(),
    _manuscript(),
    *dating_filters('manuscript_uuid__dating_uuid', 'Manuscript dating'),
    lookup_filter('formula_uuid', Formulas, 'Formula'),
    presence_filter('Formula assigned', Q(formula_uuid__isnull=False), slug='has_formula'),
    lookup_filter('formula_uuid__tradition', Traditions, 'Tradition of the formula'),
    lookup_filter('rubric_uuid', RiteNames, 'Rite'),
    presence_filter('Rite assigned', Q(rubric_uuid__isnull=False), slug='has_rite'),
    text_filter('formula_text', 'Formula text from MS'),
    text_filter(['rubric_name_from_ms', 'subrubric_name_from_ms'], 'Rubric from MS'),
    range_filter('sequence_in_ms', 'Sequence in MS'),
    range_filter('rubric_sequence', 'Rubric sequence'),
    *_folio_filters(),
    *field_filters(Content, ['original_or_added', 'similarity_by_user', 'proper_texts']),
    range_filter('similarity_levenshtein_percent', 'Levenshtein similarity (%)', integer=False, step='any'),
    lookup_filter('function_uuid', ContentFunctions, 'Function'),
    lookup_filter('subfunction_uuid', ContentFunctions, 'Subfunction'),
    lookup_filter('liturgical_genre_uuid', LiturgicalGenres, 'Liturgical genre'),
    lookup_filter('section_uuid', Sections, 'Section'),
    lookup_filter('subsection_uuid', Sections, 'Subsection'),
    lookup_filter('quire_uuid', Quires, 'Quire'),
    lookup_filter('music_notation_uuid__music_notation_name_uuid', MusicNotationNames, 'Music notation'),
    lookup_filter('edition_index_uuid', EditionContent, 'Edition entry'),
    lookup_filter('edition_index_uuid__bibliography_uuid', Bibliography, 'Edition'),
    lookup_filter('layer_uuid', Layer, 'Layer'),
    lookup_filter('mass_hour_uuid', MassHour, 'Mass / hour'),
    lookup_filter('genre_uuid', Genre, 'Genre'),
    lookup_filter('season_month_uuid', SeasonMonth, 'Season / month'),
    lookup_filter('week_uuid', Week, 'Week'),
    lookup_filter('day_uuid', Day, 'Day'),
    text_filter('cantus_id', 'Cantus ID'),
    lookup_filter('chant_mode_uuid', ChantMode, 'Chant mode'),
    lookup_filter('chant_differentia_uuid', ChantDifferentia, 'Differentia'),
    lookup_filter('melody_uuid', Melody, 'Melody'),
    lookup_filter('text_standarization_uuid', TextStandarization, 'Text standardisation'),
    text_filter(['biblical_reference'], 'Biblical reference'),
    _contributor(),
    *_entry_date(),
]

EDITION_CONTENT = [
    id_filter(),
    lookup_filter('bibliography_uuid', Bibliography, 'Edition'),
    lookup_filter('formula_uuid', Formulas, 'Formula'),
    presence_filter('Formula assigned', Q(formula_uuid__isnull=False), slug='has_formula'),
    lookup_filter('rubric_name_standarized_uuid', RiteNames, 'Rite'),
    range_filter('feast_rubric_sequence', 'Number in the edition (c.)', integer=False, step='0.1'),
    range_filter('subsequence', 'Subsequence'),
    range_filter('page', 'Page'),
    lookup_filter('function_uuid', ContentFunctions, 'Function'),
    lookup_filter('subfunction_uuid', ContentFunctions, 'Subfunction'),
    has_related_filter('content_edition_index', 'Cited by manuscript content'),
    _contributor(),
    *_entry_date(),
]

FORMULAS = [
    id_filter(),
    text_filter('co_no', 'Corpus Orationum no.'),
    text_filter('text', 'Text'),
    presence_filter('Corpus Orationum no. filled in', Q(co_no__gt=''), slug='has_co_no'),
    presence_filter('English translation', Q(translation_en__gt=''), slug='has_en'),
    presence_filter('Polish translation', Q(translation_pl__gt=''), slug='has_pl'),
    lookup_filter('tradition', Traditions, 'Tradition'),
    lookup_filter('content__manuscript_uuid', Manuscripts, 'Used in manuscript'),
    count_filter('content', 'Used in content (number of items)'),
    has_related_filter('editioncontent', 'In an edition'),
    *_entry_date(),
]

RITE_NAMES = [
    id_filter(),
    text_filter(['name', 'english_translation'], 'Name / translation'),
    lookup_filter('section_uuid', Sections, 'Section'),
    bool_filter('votive', 'Votive'),
    lookup_filter('ceremony_uuid', Ceremony, 'Ceremony'),
    presence_filter('Cantus feast code', Q(cantus_feast_code__gt=''), slug='has_cantus'),
    text_filter('cantus_feast_code', 'Cantus feast code'),
    presence_filter('English translation', Q(english_translation__gt=''), slug='has_en'),
    lookup_filter('content__manuscript_uuid', Manuscripts, 'Used in manuscript'),
    count_filter('content', 'Used in content (number of items)'),
    has_related_filter('calendar', 'Used in a calendar'),
    *_entry_date(),
]

TEXT_STANDARIZATION = [
    id_filter(),
    text_filter(['standard_incipit', 'standard_full_text'], 'Text'),
    text_filter('usu_id', 'Usuarium ID'),
    text_filter('cantus_id', 'Cantus ID'),
    text_filter('co_no', 'Corpus Orationum no.'),
    lookup_filter('formula_uuid', Formulas, 'Formula'),
    presence_filter('Formula assigned', Q(formula_uuid__isnull=False), slug='has_formula'),
]


# --------------------------------------------------------------------------- per-manuscript tables

CALENDAR = [
    id_filter(),
    _manuscript(),
    range_filter('month', 'Month'),
    range_filter('day', 'Day'),
    text_filter(['latin_name', 'feast_name'], 'Latin / feast name'),
    lookup_filter('rubric_name_standarized_uuid', RiteNames, 'Rite'),
    lookup_filter('feast_rank_uuid', FeastRanks, 'Feast rank'),
    bool_filter('rubricated', 'Rubricated'),
    bool_filter('original', 'Original'),
    text_filter('littera_dominicalis', 'Littera dominicalis'),
    range_filter('aureus_numerus', 'Aureus numerus'),
    *dating_filters('date_of_the_addition_uuid', 'Date of the addition'),
    presence_filter('Linked to content', Q(content_uuid__isnull=False), slug='has_content'),
    *_folio_filters(),
    _contributor(),
    *_entry_date(),
]

QUIRES = [
    id_filter(),
    _manuscript(),
    range_filter('sequence_of_the_quire', 'Sequence of the quire'),
    choice_filter('type_of_the_quire', 'Type of the quire', _choices(Quires, 'type_of_the_quire')),
    choice_filter('material', 'Material', _choices(Quires, 'material')),
    *_folio_filters(),
    has_related_filter('content', 'Has content'),
    _contributor(),
    *_entry_date(),
]

DECORATION = [
    id_filter(),
    _manuscript(),
    lookup_filter('decoration_type_uuid', DecorationTypes, 'Type'),
    lookup_filter('decoration_subtype_uuid', DecorationTypes, 'Subtype'),
    lookup_filter('technique_uuid', DecorationTechniques, 'Technique'),
    lookup_filter('decoration_subjects__subject_uuid', Subjects, 'Subject'),
    lookup_filter('decoration_colours__colour_uuid', Colours, 'Colour'),
    lookup_filter('decoration_characteristics__characteristics_uuid', Characteristics, 'Characteristics'),
    lookup_filter('rubric_name_standarized_uuid', RiteNames, 'Rite'),
    *field_filters(Decoration, ['original_or_added', 'location_on_the_page', 'size_characteristic', 'monochrome_or_colour']),
    *dating_filters('date_of_the_addition_uuid', 'Date of the addition'),
    range_filter('size_height_min', 'Height', lower_path='size_height_min', upper_path='size_height_max'),
    range_filter('size_width_min', 'Width', lower_path='size_width_min', upper_path='size_width_max'),
    text_filter('ornamented_text', 'Ornamented text'),
    presence_filter('Linked to content', Q(content_uuid__isnull=False), slug='has_content'),
    presence_filter('Linked to calendar', Q(calendar_uuid__isnull=False), slug='has_calendar'),
    *_folio_filters(),
    _contributor(),
    *_entry_date(),
]

LAYOUTS = [
    id_filter(),
    _manuscript(),
    text_filter('name', 'Name'),
    *field_filters(Layouts, ['how_many_columns', 'lines_per_page_maximum', 'lines_per_page_minimum',
                             'written_space_height_max', 'written_space_width_max', 'ruling_method',
                             'written_above_the_top_line', 'pricking']),
    text_filter('distance_between_horizontal_ruling', 'Horizontal ruling distance'),
    text_filter('distance_between_vertical_ruling', 'Vertical ruling distance'),
    *_folio_filters(),
    _contributor(),
    *_entry_date(),
]

MANUSCRIPT_HANDS = [
    id_filter(),
    _manuscript(),
    lookup_filter('hand_uuid', Hands, 'Hand'),
    lookup_filter('script_name_uuid', ScriptNames, 'Script'),
    text_filter('hand_name_in_ms', 'Hand name in MS'),
    range_filter('sequence_in_ms', 'Sequence in MS'),
    bool_filter('is_range_interrupted', 'Range interrupted'),
    bool_filter('is_medieval', 'Medieval'),
    bool_filter('is_main_text', 'Main text'),
    bool_filter('hand_uuid__is_identified', 'Hand identified', slug='identified'),
    *dating_filters('dating_uuid', 'Dating'),
    *_folio_filters(),
    _contributor(),
    *_entry_date(),
]

MUSIC_NOTATIONS = [
    id_filter(),
    _manuscript(),
    lookup_filter('music_notation_name_uuid', MusicNotationNames, 'Notation'),
    range_filter('sequence_in_ms', 'Sequence in MS'),
    bool_filter('original', 'Original'),
    bool_filter('on_lines', 'On lines'),
    bool_filter('music_custos', 'Custos'),
    range_filter('number_of_lines', 'Number of lines'),
    *dating_filters('dating_uuid', 'Dating'),
    *_folio_filters(),
    _contributor(),
    *_entry_date(),
]

MANUSCRIPT_WATERMARKS = [
    id_filter(),
    _manuscript(),
    lookup_filter('watermark_uuid', Watermarks, 'Watermark'),
    text_filter('where_in_manuscript', 'Where in manuscript'),
    *_entry_date(),
]

ORIGINS = [
    id_filter(),
    _manuscript(),
    lookup_filter('origins_place_uuid', Places, 'Place of origin'),
    text_filter(['origins_place_uuid__country_today_eng', 'origins_place_uuid__city_today_eng'], 'Country / city',
                slug='country_city'),
    lookup_filter('origins_date_uuid', TimeReference, 'Date (exact)'),
    *dating_filters('origins_date_uuid', 'Date'),
    bool_filter('unsure', 'Unsure'),
    _contributor(),
    *_entry_date(),
]

PROVENANCE = [
    id_filter(),
    _manuscript(),
    lookup_filter('place_uuid', Places, 'Place'),
    text_filter(['place_uuid__country_today_eng', 'place_uuid__city_today_eng'], 'Country / city', slug='country_city'),
    dating_filter('date_from_uuid', 'From (century)'),
    dating_filter('date_to_uuid', 'To (century)'),
    dating_filter('date_from_uuid', 'From (year)', years=True),
    dating_filter('date_to_uuid', 'To (year)', years=True),
    bool_filter('unsure', 'Unsure'),
    range_filter('timeline_sequence', 'Timeline sequence'),
    _contributor(),
    *_entry_date(),
]

CODICOLOGY = [
    id_filter(),
    _manuscript(),
    *field_filters(Codicology, ['number_of_parchment_folios', 'number_of_paper_leaves', 'page_size_max_height',
                                'page_size_max_width', 'paper_size_max_height', 'paper_size_max_width', 'watermarks']),
    range_filter('parchment_thickness_min', 'Parchment thickness', lower_path='parchment_thickness_min',
                 upper_path='parchment_thickness_max', integer=False, step='any'),
    lookup_filter('parchment_colour_uuid', Colours, 'Parchment colour'),
    _contributor(),
    *_entry_date(),
]

CONDITION = [
    id_filter(),
    _manuscript(),
    *field_filters(Condition, ['damage', 'parchment_shrinkage', 'illegible_text', 'ink_corrosion', 'copper_corrosion',
                               'powdering_or_cracking_paint_layer', 'conservation', 'darkening', 'water_staining',
                               'historic_repairs']),
    *dating_filters('conservation_date_uuid', 'Conservation date'),
    _contributor(),
    *_entry_date(),
]

BINDING = [
    id_filter(),
    _manuscript(),
    lookup_filter('type_of_binding_uuid', BindingTypes, 'Type'),
    lookup_filter('style_of_binding_uuid', BindingStyles, 'Style'),
    lookup_filter('place_of_origin_uuid', Places, 'Place of origin'),
    *dating_filters('date_uuid', 'Date'),
    choice_filter('category', 'Category', _choices(Binding, 'category')),
    range_filter('max_height', 'Height'),
    range_filter('max_width', 'Width'),
    range_filter('block_max', 'Block size'),
    _contributor(),
    *_entry_date(),
]


def _link_table(field, target, title):
    return [id_filter(), _manuscript(), lookup_filter(field, target, title), *_entry_date()]


CLLA = [
    id_filter(),
    _manuscript(),
    text_filter('clla_no', 'CLLA no.'),
    text_filter('liturgical_genre', 'Liturgical genre'),
    text_filter('provenance', 'Provenance'),
    lookup_filter('dating_uuid', TimeReference, 'Dating (exact)'),
    *dating_filters('dating_uuid', 'Dating'),
    *_entry_date(),
]


# --------------------------------------------------------------------------- vocabularies

PLACES = [
    id_filter(),
    choice_filter('place_type', 'Place type', _choices(Places, 'place_type')),
    text_filter(['country_today_eng', 'country_today_local_language', 'country_historic_eng'], 'Country'),
    text_filter(['region_today_eng', 'region_today_local_language', 'region_historic_eng'], 'Region'),
    text_filter(['city_today_eng', 'city_today_local_language', 'city_historic_eng', 'city_historic_latin'], 'City'),
    text_filter(['repository_today_eng', 'repository_today_local_language', 'repository_historic_eng'], 'Repository'),
    range_filter('longitude', 'Longitude', integer=False, step='any'),
    range_filter('latitude', 'Latitude', integer=False, step='any'),
    presence_filter('Coordinates filled in', Q(longitude__isnull=False, latitude__isnull=False), slug='has_coords'),
    has_related_filter('manuscripts', 'Repository of a manuscript'),
    has_related_filter('manuscripts_origin', 'Place of origin of a manuscript'),
    has_related_filter('provenance', 'Provenance of a manuscript'),
    *_entry_date(),
]

TIME_REFERENCE = [
    id_filter(),
    text_filter('time_description', 'Description'),
    range_filter('century_from', 'Century', lower_path='century_from', upper_path='century_to', slug='century'),
    range_filter('year_from', 'Year', lower_path='year_from', upper_path='year_to', slug='year'),
    has_related_filter('manuscripts_dating', 'Dating of a manuscript'),
    *_entry_date(),
]

BIBLIOGRAPHY = [
    id_filter(),
    text_filter('title', 'Title'),
    text_filter('author', 'Author'),
    text_filter('shortname', 'Short name'),
    range_filter('year', 'Year'),
    range_filter('hierarchy', 'Hierarchy'),
    presence_filter('In Zotero', Q(zotero_id__gt=''), slug='zotero'),
    presence_filter('Has a short name', Q(shortname__gt=''), slug='has_short'),
    lookup_filter('manuscriptbibliography__manuscript_uuid', Manuscripts, 'Cited for manuscript'),
    has_related_filter('editioncontent', 'Is an edition (has entries)'),
    *_entry_date(),
]

CONTRIBUTORS = [
    id_filter(),
    text_filter(['first_name', 'last_name', 'initials'], 'Name'),
    text_filter('affiliation', 'Affiliation'),
    has_related_filter('content_contributors', 'Contributed content'),
    has_related_filter('manuscripts_contributors', 'Contributed manuscripts'),
    *_entry_date(),
]

HANDS = [
    id_filter(),
    text_filter(['name', 'rism'], 'Name / RISM'),
    bool_filter('is_identified', 'Identified'),
    *dating_filters('dating_uuid', 'Dating'),
    lookup_filter('manuscripthands__manuscript_uuid', Manuscripts, 'In manuscript'),
    *_entry_date(),
]

WATERMARKS = [
    id_filter(),
    text_filter(['name', 'comment'], 'Name / comment'),
    range_filter('external_id', 'External ID'),
    lookup_filter('manuscriptwatermarks__manuscript_uuid', Manuscripts, 'In manuscript'),
    _contributor(),
    *_entry_date(),
]

CONTENT_FUNCTIONS = [
    id_filter(),
    text_filter('name', 'Name'),
    lookup_filter('parent_function_uuid', ContentFunctions, 'Parent function'),
    presence_filter('Top level', Q(parent_function_uuid__isnull=True), slug='top'),
    presence_filter('Cantus codes', Q(cantus_codes__gt=''), slug='has_cantus'),
    has_related_filter('content_main_function', 'Used in content'),
    *_entry_date(),
]

SECTIONS = [
    id_filter(),
    text_filter('name', 'Name'),
    lookup_filter('parent_section_uuid', Sections, 'Parent section'),
    presence_filter('Top level', Q(parent_section_uuid__isnull=True), slug='top'),
    *_entry_date(),
]

ATTRIBUTE_DEBATE = [
    id_filter(),
    ('content_type', RelatedOnlyFieldListFilter),
    text_filter('field_name', 'Field'),
    text_filter('text', 'Text'),
    lookup_filter('bibliography', Bibliography, 'Bibliography'),
    ('timestamp', DateFieldListFilter),
]

DECORATION_TYPES = [
    id_filter(), text_filter('name', 'Name'),
    lookup_filter('parent_type_uuid', DecorationTypes, 'Parent type'),
    presence_filter('Top level', Q(parent_type_uuid__isnull=True), slug='top'),
]

COLOURS = [
    id_filter(), text_filter(['name', 'rgb'], 'Name / RGB'),
    lookup_filter('parent_colour_uuid', Colours, 'Parent colour'),
    presence_filter('Top level', Q(parent_colour_uuid__isnull=True), slug='top'),
]


def _decoration_link(field, target, title):
    return [
        id_filter(),
        lookup_filter('decoration_uuid__manuscript_uuid', Manuscripts, 'Manuscript'),
        lookup_filter(field, target, title),
    ]


IMPROVE_OUR_DATA = [
    id_filter(),
    text_filter(['name', 'ms_signature', 'email', 'message'], 'Text'),
    bool_filter('changes_made', 'Changes made'),
    lookup_filter('checked_by', Contributors, 'Checked by'),
    *_entry_date(),
]

TRADITIONS = [
    id_filter(), text_filter('name', 'Name'),
    lookup_filter('genre_uuid', LiturgicalGenres, 'Liturgical genre'),
    count_filter('formulas_traditions', 'Number of formulas'),
]

SHORT_NAME_VOCABULARY = [id_filter(), text_filter(['short_name', 'name'], 'Short name / name')]

CHANT_DIFFERENTIA = [
    id_filter(),
    text_filter('short_name', 'Differentia ID'),
    lookup_filter('chant_mode_uuid', ChantMode, 'Mode'),
    text_filter('other_mode', 'Other mode'),
    text_filter('saeculorum', 'Saeculorum'),
    text_filter('amen', 'Amen'),
    has_related_filter('content_chant_differentia', 'Used in content'),
]

MELODY = [
    id_filter(),
    text_filter('melody_id', 'Melody ID'),
    text_filter('cantus_id', 'Cantus ID'),
    text_filter('genre', 'Genre'),
    text_filter('mode', 'Mode'),
    has_related_filter('content_melody', 'Used in content'),
]

TOPIC = [
    id_filter(), text_filter('name', 'Name'),
    lookup_filter('section_uuid', Sections, 'Section'),
    bool_filter('votive', 'Votive'),
    lookup_filter('parent_uuid', Topic, 'Parent topic'),
    presence_filter('Top level', Q(parent_uuid__isnull=True), slug='top'),
]

AI_QUERY = [
    id_filter(),
    ('user', RelatedOnlyFieldListFilter),
    ('status', AllValuesFieldListFilter),
    range_filter('project_id', 'Project ID'),
    text_filter('question', 'Question'),
    range_filter('execution_time', 'Execution time (s)', integer=False, step='any'),
    ('created_at', DateFieldListFilter),
    presence_filter('Failed', Q(error__gt=''), slug='failed'),
]


#: model -> list_filter
FILTERS = {
    Manuscripts: MANUSCRIPTS,
    Content: CONTENT,
    EditionContent: EDITION_CONTENT,
    Formulas: FORMULAS,
    RiteNames: RITE_NAMES,
    TextStandarization: TEXT_STANDARIZATION,
    Calendar: CALENDAR,
    Quires: QUIRES,
    Decoration: DECORATION,
    Layouts: LAYOUTS,
    ManuscriptHands: MANUSCRIPT_HANDS,
    ManuscriptMusicNotations: MUSIC_NOTATIONS,
    ManuscriptWatermarks: MANUSCRIPT_WATERMARKS,
    Origins: ORIGINS,
    Provenance: PROVENANCE,
    Codicology: CODICOLOGY,
    Condition: CONDITION,
    Binding: BINDING,
    Clla: CLLA,
    ManuscriptGenres: _link_table('genre_uuid', LiturgicalGenres, 'Liturgical genre'),
    ManuscriptBibliography: _link_table('bibliography_uuid', Bibliography, 'Bibliography'),
    MSProjects: _link_table('project_uuid', Projects, 'Project'),
    ManuscriptBindingMaterials: _link_table('material_uuid', BindingMaterials, 'Material'),
    ManuscriptBindingDecorations: _link_table('decoration_uuid', BindingDecorationTypes, 'Decoration'),
    ManuscriptBindingComponents: _link_table('component_uuid', BindingComponents, 'Component'),
    DecorationSubjects: _decoration_link('subject_uuid', Subjects, 'Subject'),
    DecorationColours: _decoration_link('colour_uuid', Colours, 'Colour'),
    DecorationCharacteristics: _decoration_link('characteristics_uuid', Characteristics, 'Characteristics'),
    Places: PLACES,
    TimeReference: TIME_REFERENCE,
    Bibliography: BIBLIOGRAPHY,
    Contributors: CONTRIBUTORS,
    Hands: HANDS,
    Watermarks: WATERMARKS,
    ContentFunctions: CONTENT_FUNCTIONS,
    Sections: SECTIONS,
    AttributeDebate: ATTRIBUTE_DEBATE,
    DecorationTypes: DECORATION_TYPES,
    Colours: COLOURS,
    ImproveOurDataEntry: IMPROVE_OUR_DATA,
    Traditions: TRADITIONS,
    ChantDifferentia: CHANT_DIFFERENTIA,
    Melody: MELODY,
    Topic: TOPIC,
    AIQuery: AI_QUERY,
    ChantMode: SHORT_NAME_VOCABULARY + [has_related_filter('content_chant_mode', 'Used in content')],
    Layer: SHORT_NAME_VOCABULARY + [has_related_filter('content', 'Used in content')],
    Genre: SHORT_NAME_VOCABULARY + [
        lookup_filter('types', Type, 'Type'), lookup_filter('layers', Layer, 'Layer'),
        has_related_filter('content_genre', 'Used in content')],
    MassHour: SHORT_NAME_VOCABULARY + [lookup_filter('type_uuid', Type, 'Type')],
    SeasonMonth: SHORT_NAME_VOCABULARY + [choice_filter('kind', 'Kind', _choices(SeasonMonth, 'kind'))],
    Week: SHORT_NAME_VOCABULARY,
    Day: SHORT_NAME_VOCABULARY + [choice_filter('part', 'Part', _choices(Day, 'part'))],
    Type: SHORT_NAME_VOCABULARY,
    LiturgicalGenresNames: [id_filter(), text_filter('title', 'Title'),
                            lookup_filter('genre_uuid', LiturgicalGenres, 'Liturgical genre')],
    LiturgicalGenres: [id_filter(), text_filter('title', 'Title'),
                       has_related_filter('content_genres', 'Used in content')],
    Ceremony: [id_filter(), text_filter(['name', 'latin_keywords', 'short_description'], 'Text'),
               count_filter('ritenames', 'Number of rites')],
    Projects: _name_vocabulary(count_filter('msprojects', 'Number of manuscripts')),
    ScriptNames: _name_vocabulary(used=(('manuscripts', 'Main script of a manuscript'),
                                        ('manuscripthands', 'Script of a hand'))),
    MusicNotationNames: _name_vocabulary(used=(('manuscriptmusicnotations', 'Used in a manuscript'),)),
    BindingTypes: _name_vocabulary(),
    BindingStyles: _name_vocabulary(),
    BindingMaterials: _name_vocabulary(),
    BindingComponents: _name_vocabulary(),
    BindingDecorationTypes: _name_vocabulary(),
    DecorationTechniques: _name_vocabulary(),
    Characteristics: _name_vocabulary(),
    Subjects: _name_vocabulary(used=(('decoration_subject', 'Used in a decoration'),)),
    FeastRanks: _name_vocabulary(),
}

#: Models whose search box should also find a row by its exact numeric id.
SEARCH_BY_ID = (
    Manuscripts, Content, Formulas, RiteNames, EditionContent, TextStandarization, Places, TimeReference,
    Bibliography, ContentFunctions, Sections, Subjects, Ceremony, Topic, ChantDifferentia,
)
