from django.db import models
from django.core.validators import RegexValidator
import re
from django.contrib.contenttypes.models import ContentType #dla komentarzy
from django.utils.functional import cached_property
from django.contrib.auth.models import User
from django.conf import settings

#For saving thumbnails:
from PIL import Image as PILImage
from io import BytesIO
from django.core.files import File
import os
import uuid

from Levenshtein import distance


MANUSCRIPT_SYNC_STATUS_CHOICES = [
    ("in_preparation", "in preparation"),
    ("ready", "ready"),
    ("synchronized", "synchronized"),
    ("updated", "updated"),
    ("deleted", "deleted"),
]

def toRoman(num):
    if not num:
        return ""

    chlist = "VXLCDM"
    rev = [int(ch) for ch in reversed(str(num))]
    chlist = ["I"] + [chlist[i % len(chlist)] + "\u0304" * (i // len(chlist))
                    for i in range(0, len(rev) * 2)]

    def period(p: int, ten: str, five: str, one: str) -> str:
        if p == 9:
            return one + ten
        elif p >= 5:
            return five + one * (p - 5)
        elif p == 4:
            return one + five
        else:
            return one * p

    return "".join(reversed([period(rev[i], chlist[i * 2 + 2], chlist[i * 2 + 1], chlist[i * 2])
                            for i in range(0, len(rev))]))

#from osm_field.fields import LatitudeField, LongitudeField, OSMField
from django.core.validators import MaxValueValidator, MinValueValidator

class DecorationTypes(models.Model):
    name = models.CharField(max_length=128)
    parent_type_uuid = models.ForeignKey('self', models.CASCADE, to_field='uuid', db_column='parent_type_uuid', blank=True, null=True)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'decoration_types'
        verbose_name_plural = 'Decoration Types'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='decorationtypes_name_uniq'),
        ]

    def __str__(self):
        return self.name

class DecorationTechniques(models.Model):
    name = models.CharField(max_length=128)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'decoration_techniques'
        verbose_name_plural = 'Decoration Techniques'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='decorationtechniques_name_uniq'),
        ]

    def __str__(self):
        return self.name

class Characteristics(models.Model):
    name = models.CharField(max_length=128)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'characteristics'
        verbose_name_plural = 'Characteristics'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='characteristics_name_uniq'),
        ]

    def __str__(self):
        return self.name

class Subjects(models.Model):
    name = models.CharField(max_length=128)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'subjects'
        verbose_name_plural = 'Subjects'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='subjects_name_uniq'),
        ]

    def __str__(self):
        return self.name

class Colours(models.Model):
    name = models.CharField(max_length=128)
    rgb = models.CharField(max_length=8, blank=True, null=True)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)
    
    parent_colour_uuid = models.ForeignKey('self', models.CASCADE, to_field='uuid', db_column='parent_colour_uuid', blank=True, null=True)


    class Meta:
        #managed = False
        db_table = 'colours'
        verbose_name_plural = 'Colours'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='colours_name_uniq'),
            models.UniqueConstraint(fields=['rgb'], name='colours_rgb_uniq'),
        ]

    def __str__(self):
        return self.name

class FeastRanks(models.Model):
    name = models.CharField(max_length=128)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'feast_ranks'
        verbose_name_plural = 'Feast Ranks'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='feastranks_name_uniq'),
        ]

    def __str__(self):
        return self.name

#[ ] TODO Uwzględnić  verbose name przy wyświetlaniu w view
class Calendar(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey('Manuscripts', models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_calendar', null=True, blank=True)
    where_in_ms_from = models.CharField(max_length=32, default="")
    where_in_ms_to = models.CharField(max_length=32, null=True, blank=True, default="")
    digital_page_number = models.PositiveIntegerField(null=True, blank=True)

    #folio_starting = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    #folio_ending = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    #pagination_from = models.IntegerField( null=True, blank=True)
    #pagination_to = models.IntegerField(null=True, blank=True)

    rubric_name_standarized_uuid = models.ForeignKey('RiteNames', models.PROTECT, to_field='uuid', db_column='rubric_name_standarized_uuid', null=True, blank=True)
    content_uuid = models.ForeignKey('Content', models.SET_NULL, to_field='uuid', db_column='content_uuid', related_name='calendar_content', null=True, blank=True)

    month = models.IntegerField( null=True, blank=True)
    day = models.IntegerField( null=True, blank=True)
    latin_name = models.CharField(max_length=128,verbose_name="Latin name of the date from ms")
    feast_name = models.CharField(max_length=128,verbose_name="feast name")

    feast_rank_uuid = models.ForeignKey('FeastRanks', models.PROTECT, to_field='uuid', db_column='feast_rank_uuid', related_name='calendar_feast', null=True, blank=True)

    rubricated = models.BooleanField(null=True, blank=True)
    littera_dominicalis = models.CharField(max_length=2)
    aureus_numerus = models.IntegerField( null=True, blank=True)

    readonly_fields = ('aureus_numerus_roman',)
    aureus_numerus_roman = models.CharField(max_length=20, blank=True, null=True)

    other_remarks = models.CharField(max_length=128,verbose_name="other remarks from ms", null=True, blank=True)
    original = models.BooleanField(null=True, blank=True)

    date_of_the_addition_uuid = models.ForeignKey('TimeReference', models.PROTECT, to_field='uuid', db_column='date_of_the_addition_uuid', related_name='calendar_addition_dating', blank=True, null=True)

    comments = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    def save(self, *args, **kwargs):
        # Update the aureus_numerus_roman field before saving
        self.aureus_numerus_roman = toRoman(self.aureus_numerus)  # Adjust this based on your logic

        super().save(*args, **kwargs)


    class Meta:
        #managed = False
        db_table = 'calendar'
        verbose_name_plural = 'Calendar'

    def __str__(self):
        return self.latin_name

class DecorationSubjects(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    decoration_uuid = models.ForeignKey('Decoration', models.SET_NULL, to_field='uuid', db_column='decoration_uuid', related_name='decoration_subjects', null=True, blank=True)
    subject_uuid = models.ForeignKey('Subjects', models.PROTECT, to_field='uuid', db_column='subject_uuid', related_name='decoration_subject', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'decoration_subjects'
        verbose_name_plural = 'Decoration Subjects'

    def __str__(self):
        return str(self.decoration) +" / "+ str(self.subject)


class DecorationColours(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    decoration_uuid = models.ForeignKey('Decoration', models.SET_NULL, to_field='uuid', db_column='decoration_uuid', related_name='decoration_colours', null=True, blank=True)
    colour_uuid = models.ForeignKey('Colours', models.PROTECT, to_field='uuid', db_column='colour_uuid', related_name='decoration_colour', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'decoration_colours'
        verbose_name_plural = 'Decoration Colours'

    def __str__(self):
        return str(self.decoration) +" / "+ str(self.colour)

class DecorationCharacteristics(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    decoration_uuid = models.ForeignKey('Decoration', models.SET_NULL, to_field='uuid', db_column='decoration_uuid', related_name='decoration_characteristics', null=True, blank=True)
    characteristics_uuid = models.ForeignKey('Characteristics', models.PROTECT, to_field='uuid', db_column='characteristics_uuid', related_name='decoration_characteristics', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'decoration_characteristics'
        verbose_name_plural = 'Decoration characteristics'

    def __str__(self):
        return str(self.decoration) +" / "+ str(self.characteristics)

class Decoration(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey('Manuscripts', models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_decorations', null=True, blank=True)
    original_or_added = models.CharField(max_length=10,choices=[("ORIGINAL", "original"),("ADDED", "added")], blank=True, null=True)
    date_of_the_addition_uuid = models.ForeignKey('TimeReference', models.PROTECT, to_field='uuid', db_column='date_of_the_addition_uuid', related_name='decoration_dating', blank=True, null=True)

    content_uuid = models.ForeignKey('Content', models.SET_NULL, to_field='uuid', db_column='content_uuid', related_name='content_decoration', blank=True, null=True)
    calendar_uuid = models.ForeignKey('Calendar', models.SET_NULL, to_field='uuid', db_column='calendar_uuid', related_name='calendar_decoration', blank=True, null=True)

    where_in_ms_from = models.CharField(max_length=32, default="")
    where_in_ms_to = models.CharField(max_length=32, null=True, blank=True, default="")
    digital_page_number = models.PositiveIntegerField(null=True, blank=True)
    
    location_on_the_page = models.CharField(max_length=10,choices=[("WITHIN", "within the column"),("MARGIN", "on the margin"),("IN_TEXT", "in the text line")], blank=True, null=True)

    decoration_type_uuid = models.ForeignKey('DecorationTypes', models.PROTECT, to_field='uuid', db_column='decoration_type_uuid', related_name='decoration_type', null=True, blank=True)
    decoration_subtype_uuid = models.ForeignKey('DecorationTypes', models.PROTECT, to_field='uuid', db_column='decoration_subtype_uuid', related_name='decoration_subtype', null=True, blank=True)

    size_characteristic = models.CharField(max_length=10,choices=[("SMALL", "small"),("1LINE", "1-line"),("2LINES", "2-lines"),("3LINES", "3-lines"),("1SYSTEM", "1-system"),("2SYSTEMS", "2-systems"),("LARGE", "large"),("FULL", "full page")], blank=True, null=True)
    size_height_min = models.PositiveIntegerField(blank=True, null=True)
    size_height_max = models.PositiveIntegerField(blank=True, null=True)

    size_width_min = models.PositiveIntegerField(blank=True, null=True)
    size_width_max = models.PositiveIntegerField(blank=True, null=True)
    
    #decoration_colour = models.ForeignKey('Colours', models.DO_NOTHING, related_name='decoration_colour', blank=True, null=True)

    monochrome_or_colour = models.CharField(max_length=2,choices=[("M", "monochromatic"),("B", "bicolored"),("C", "multicolored")], blank=True, null=True)

    #characteristic = models.ForeignKey('Characteristics', models.DO_NOTHING, related_name='decoration_characteristic', blank=True, null=True)
    technique_uuid = models.ForeignKey('DecorationTechniques', models.PROTECT, to_field='uuid', db_column='technique_uuid', related_name='decoration_technique', null=True, blank=True)

    #subject = models.ForeignKey('Subjects', models.DO_NOTHING, related_name='decoration_subject')
    ornamented_text = models.CharField(max_length=128, blank=True, null=True)

    rubric_name_standarized_uuid = models.ForeignKey('RiteNames', models.PROTECT, to_field='uuid', db_column='rubric_name_standarized_uuid', null=True, blank=True)

    comments = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)


    class Meta:
        #managed = False
        db_table = 'decoration'
        verbose_name_plural = 'Decoration'

    def __str__(self):
        name = ""
        if self.manuscript:
            name += str(self.manuscript)
        name += " ("+str(self.where_in_ms_from)+")"
        return name

class ManuscriptBibliography(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    bibliography_uuid = models.ForeignKey('Bibliography', models.PROTECT, to_field='uuid', db_column='bibliography_uuid', null=True, blank=True)
    manuscript_uuid = models.ForeignKey('Manuscripts', models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_bibliography', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'manuscript_bibliography'
        verbose_name_plural = 'Manuscript Bibliography'

    def __str__(self):
        name = ""
        if self.manuscript:
            name += str(self.manuscript)
        if self.bibliography:
            name += " / "+ str(self.bibliography)
        return name

class Bibliography(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    title = models.CharField(max_length=128)
    author = models.CharField(max_length=128,blank=True, null=True)
    shortname = models.CharField(max_length=5,blank=True, null=True)
    year = models.IntegerField(blank=True, null=True)
    zotero_id = models.CharField(max_length=128,blank=True, null=True)
    hierarchy = models.IntegerField(blank=True, null=True)
    version = models.PositiveIntegerField(default=1)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'bibliography'
        verbose_name_plural = 'Bibliography'

    def __str__(self):
        return self.title

class AttributeDebate(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    text = models.CharField(max_length=256)
    timestamp = models.DateTimeField(auto_now_add=True)

    bibliography = models.ForeignKey('Bibliography', models.DO_NOTHING)

    #Odwołanie do konkretnego wpisu dowolnego modelu:
    #(typ modelu):
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_uuid = models.UUIDField(db_index=True, null=True, blank=True)

    # Pole do przechowywania nazwy pola komentowanego:
    field_name = models.CharField(max_length=255) 

    @property
    def content_object(self):
        if not getattr(self, 'content_type_id', None) or not self.object_uuid:
            return None

        try:
            model_class = self.content_type.model_class()
            if model_class is None or not hasattr(model_class, 'uuid'):
                return None

            return model_class.objects.filter(uuid=self.object_uuid).first()
        except Exception:
            return None

    @content_object.setter
    def content_object(self, instance):
        if instance is None:
            self.object_uuid = None
            return

        self.content_type = ContentType.objects.get_for_model(instance)
        self.object_uuid = getattr(instance, 'uuid', None)

    @classmethod
    def for_instance(cls, instance):
        content_type = ContentType.objects.get_for_model(instance)
        object_uuid = getattr(instance, 'uuid', None)
        queryset = cls.objects.filter(content_type=content_type)
        if object_uuid:
            return queryset.filter(object_uuid=object_uuid)
        return queryset.none()

    def save(self, *args, **kwargs):
        if self.uuid is None:
            self.uuid = uuid.uuid4()

        model_class = self.content_type.model_class() if getattr(self, 'content_type_id', None) else None
        if model_class is not None and hasattr(model_class, 'uuid') and self.object_uuid is not None:
            self.object_uuid = model_class.objects.filter(uuid=self.object_uuid).values_list('uuid', flat=True).first()
        super().save(*args, **kwargs)

    class Meta:
        #managed = False
        db_table = 'attribute_debate'
        verbose_name_plural = 'Attribute Debate'

    def __str__(self):
        return str(self.field_name) + self.text + ' by '+ str(self.bibliography)

class Condition(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey('Manuscripts', models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_condition', null=True, blank=True)
    damage = models.CharField(max_length=10,choices=[("very", "very damaged"),("average", "average damaged"),("slightly","slightly damaged")], blank=True, null=True)

    parchment_shrinkage = models.BooleanField(null=True)
    illegible_text = models.BooleanField(null=True)
    ink_corrosion = models.BooleanField(null=True)
    copper_corrosion = models.BooleanField(null=True)
    powdering_or_cracking_paint_layer = models.BooleanField(null=True)
    conservation = models.BooleanField(null=True)
    conservation_date_uuid = models.ForeignKey('TimeReference', models.PROTECT, to_field='uuid', db_column='conservation_date_uuid', related_name='%(class)s_conservation_dating', null=True, blank=True)
    darkening = models.BooleanField(null=True)
    water_staining = models.BooleanField(null=True)
    historic_repairs = models.BooleanField(null=True)

    comments = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'condition'
        verbose_name_plural = 'Condition'

    def __str__(self):
        return str(self.manuscript) + ' (condition)'

class EditionContent(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    bibliography_uuid = models.ForeignKey('Bibliography', models.PROTECT, to_field='uuid', db_column='bibliography_uuid', null=True, blank=True)
    formula_uuid = models.ForeignKey('Formulas', models.PROTECT, to_field='uuid', db_column='formula_uuid', null=True, blank=True)
    rubric_name_standarized_uuid = models.ForeignKey('RiteNames', models.PROTECT, to_field='uuid', db_column='rubric_name_standarized_uuid', null=True, blank=True)
    feast_rubric_sequence = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    subsequence = models.PositiveIntegerField( null=True, blank=True)
    page = models.PositiveIntegerField( null=True, blank=True)
    function_uuid = models.ForeignKey('ContentFunctions', models.PROTECT, to_field='uuid', db_column='function_uuid', related_name='%(class)s_main_function', null=True, blank=True)
    subfunction_uuid = models.ForeignKey('ContentFunctions', models.PROTECT, to_field='uuid', db_column='subfunction_uuid', related_name='%(class)s_sub_function', null=True, blank=True)
    
    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    #filled_automatically:
    #formula_text_standarized


    def __str__(self):
        #Weź pierwsze z bibliografii i jeśli ma ma skrót to skrót + 'c.' wtedy chapter/subsequence i 'p.' wtedy page
        txt = str(self.bibliography)
        if hasattr(self.bibliography , 'shortname'):
            txt = self.bibliography.shortname

        if self.feast_rubric_sequence is not None:
            txt += ' c.'+str(self.feast_rubric_sequence)
            if self.subsequence is not None:
                txt += '/'+str(self.subsequence)

        if self.page is not None:
            txt += ' p.'+str(self.page)

        return txt



class Sections(models.Model):
    name = models.CharField(max_length=128)
    parent_section_uuid = models.ForeignKey('self', models.CASCADE, to_field='uuid', db_column='parent_section_uuid', blank=True, null=True)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'sections'
        verbose_name_plural = 'Sections'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='sections_name_uniq'),
        ]

    def __str__(self):
        return self.name

class ContentFunctions(models.Model):
    name = models.CharField(max_length=128)
    parent_function_uuid = models.ForeignKey('self', models.CASCADE, to_field='uuid', db_column='parent_function_uuid', blank=True, null=True)
    # Cantus Index genre codes (field_genre) mapped to this function, comma-separated
    # without spaces, e.g. "A,ANT". Case-sensitive: "Gr" and "GR" are different codes.
    # A code may belong to one function only — enforced in clean(), not by the DB.
    cantus_codes = models.CharField(max_length=128, null=True, blank=True)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'content_functions'
        verbose_name_plural = 'Content functions'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='contentfunctions_name_uniq'),
        ]

    def __str__(self):
        return self.name

    @staticmethod
    def split_cantus_codes(value):
        return [code for code in (value or '').split(',') if code]

    @classmethod
    def cantus_code_owners(cls, exclude_pk=None):
        """Map every assigned Cantus code to the name of the function holding it."""
        queryset = cls.objects.exclude(cantus_codes__isnull=True).exclude(cantus_codes='')
        if exclude_pk is not None:
            queryset = queryset.exclude(pk=exclude_pk)
        owners = {}
        for name, codes in queryset.values_list('name', 'cantus_codes'):
            for code in cls.split_cantus_codes(codes):
                owners.setdefault(code, name)
        return owners

    def clean_cantus_codes(self):
        """Normalise ``cantus_codes`` and refuse a code already held by another function."""
        from django.core.exceptions import ValidationError

        if not self.cantus_codes or not self.cantus_codes.strip():
            self.cantus_codes = None
            return

        codes = [code.strip() for code in self.cantus_codes.split(',') if code.strip()]
        errors = []
        if any(any(char.isspace() for char in code) for code in codes):
            errors.append('Cantus codes must be separated by commas and contain no spaces.')
        duplicates = sorted({code for code in codes if codes.count(code) > 1})
        if duplicates:
            errors.append(f'Repeated Cantus code(s): {", ".join(duplicates)}.')

        owners = self.cantus_code_owners(exclude_pk=self.pk)
        for code in codes:
            if code in owners:
                errors.append(f'Cantus code "{code}" is already assigned to "{owners[code]}".')

        if errors:
            raise ValidationError({'cantus_codes': errors})
        self.cantus_codes = ','.join(codes)

    def clean(self):
        super().clean()
        self.clean_cantus_codes()

class Contributors(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    initials = models.CharField(max_length=4)
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    affiliation = models.CharField(max_length=100,null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    url = models.URLField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'contributors'
        verbose_name_plural = 'Contributors'

    def __str__(self):
        return f"{self.first_name} {self.last_name}"

"""
class Authors(models.Model):
    initials = models.CharField(max_length=4)
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    affiliation = models.CharField(max_length=100,null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    url = models.URLField(null=True, blank=True)

    class Meta:
        db_table = 'authors'
        verbose_name_plural = 'Authors'

    def __str__(self):
        return f"{self.first_name} {self.last_name}"
"""

class UserOpenAIAPIKey(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    api_key = models.CharField(max_length=100)

    class Meta:
        db_table = 'user_openai_api_key'
        verbose_name_plural = 'Users OpenAI API Keys'

class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    edit_mode = models.BooleanField(default=False)

class Content(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)

    def calc_last_sequence():
        # Znajdź maksymalną wartość 'pole_liczbowe' wśród wszystkich obiektów tego samego typu
        max_value = Content.objects.aggregate(max_value=models.Max('sequence_in_ms'))['max_value']
        # Sprawdź, czy max_value istnieje (bazie danych jest co najmniej jeden rekord)
        # i zwróć wartość o 1 większą niż maksymalna wartość
        if max_value is not None:
            return max_value + 1
        else:
            return 1  # Jeśli nie ma rekordów, zwróć 1 jako wartość domyślną

    manuscript_uuid = models.ForeignKey('Manuscripts', models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_content', null=True, blank=True)
    formula_uuid = models.ForeignKey('Formulas', models.PROTECT, to_field='uuid', db_column='formula_uuid', null=True, blank=True)
    rubric_uuid = models.ForeignKey('RiteNames', models.PROTECT, to_field='uuid', db_column='rubric_uuid', null=True, blank=True)
    rubric_name_from_ms = models.CharField(max_length=1024, null=True, blank=True)
    subrubric_name_from_ms = models.TextField(null=True, blank=True)
    rubric_sequence = models.PositiveIntegerField(null=True, blank=True, default=calc_last_sequence)

    formula_text = models.TextField(null=True, blank=True)
    #folio_starting = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    #folio_ending = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    #pagination_from = models.IntegerField( null=True, blank=True)
    #pagination_to = models.IntegerField(null=True, blank=True)
    sequence_in_ms = models.PositiveIntegerField(null=True, blank=True, default=calc_last_sequence)
    where_in_ms_from = models.CharField(max_length=32, default="")
    where_in_ms_to = models.CharField(max_length=32, null=True, blank=True, default="")
    digital_page_number = models.PositiveIntegerField(null=True, blank=True)

    original_or_added = models.CharField(max_length=10,choices=[("ORIGINAL", "original"),("ADDED", "added")], blank=True, null=True)
    
    liturgical_genre_uuid = models.ForeignKey('LiturgicalGenres', models.PROTECT, to_field='uuid', db_column='liturgical_genre_uuid', related_name='content_genres', null=True, blank=True)
    quire_uuid = models.ForeignKey('Quires', models.SET_NULL, to_field='uuid', db_column='quire_uuid', null=True, blank=True)
    section_uuid = models.ForeignKey('Sections', models.PROTECT, to_field='uuid', db_column='section_uuid', related_name='%(class)s_main_section', null=True, blank=True)
    subsection_uuid = models.ForeignKey('Sections', models.PROTECT, to_field='uuid', db_column='subsection_uuid', related_name='%(class)s_sub_section', null=True, blank=True)
    music_notation_uuid = models.ForeignKey('ManuscriptMusicNotations', models.SET_NULL, to_field='uuid', db_column='music_notation_uuid', null=True, blank=True)
    function_uuid = models.ForeignKey('ContentFunctions', models.PROTECT, to_field='uuid', db_column='function_uuid', related_name='%(class)s_main_function', null=True, blank=True)
    subfunction_uuid = models.ForeignKey('ContentFunctions', models.PROTECT, to_field='uuid', db_column='subfunction_uuid', related_name='%(class)s_sub_function', null=True, blank=True)
    biblical_reference = models.CharField(max_length=31, null=True, blank=True)
    reference_to_other_items = models.CharField(max_length=127, null=True, blank=True)
    similarity_by_user = models.CharField(max_length=4,choices=[("0", "the formula not in the editions"),("0.5", "paraphrase"),("1", "exact match")], blank=True, null=True)
    proper_texts = models.BooleanField(null=True, blank=True)

    similarity_levenshtein = models.FloatField(null=True, blank=True)  # Add a field to store similarity
    similarity_levenshtein_percent = models.FloatField(null=True, blank=True)  # Add a field to store similarity


    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    #filled_automatically:
    #formula_text_standarized

    edition_index_uuid = models.ForeignKey('EditionContent', models.PROTECT, to_field='uuid', db_column='edition_index_uuid', related_name='%(class)s_edition_index', null=True, blank=True)
    edition_subindex = models.CharField(max_length=1024, null=True, blank=True)
    
    comments = models.TextField(blank=True, null=True)

    #New columns inspired by USUARIUM project:
    text_standarization_uuid = models.ForeignKey('TextStandarization', models.PROTECT, to_field='uuid', db_column='text_standarization_uuid', blank=True, null=True)
    layer_uuid = models.ForeignKey('Layer', models.PROTECT, to_field='uuid', db_column='layer_uuid', blank=True, null=True)

    mass_hour_uuid = models.ForeignKey('MassHour', models.PROTECT, to_field='uuid', db_column='mass_hour_uuid', related_name='%(class)s_mass_hour', blank=True, null=True)
    genre_uuid = models.ForeignKey('Genre', models.PROTECT, to_field='uuid', db_column='genre_uuid', related_name='%(class)s_genre', blank=True, null=True)
    season_month_uuid = models.ForeignKey('SeasonMonth', models.PROTECT, to_field='uuid', db_column='season_month_uuid', related_name='%(class)s_season_month', blank=True, null=True)
    week_uuid = models.ForeignKey('Week', models.PROTECT, to_field='uuid', db_column='week_uuid', related_name='%(class)s_week', blank=True, null=True)
    day_uuid = models.ForeignKey('Day', models.PROTECT, to_field='uuid', db_column='day_uuid', related_name='%(class)s_day', blank=True, null=True)

    #Cantus Index fields (https://cantusdatabase.org/description/):
    cantus_id = models.CharField(max_length=32, null=True, blank=True, db_index=True)
    chant_mode_uuid = models.ForeignKey('ChantMode', models.PROTECT, to_field='uuid', db_column='chant_mode_uuid', related_name='%(class)s_chant_mode', blank=True, null=True)
    chant_differentia_uuid = models.ForeignKey('ChantDifferentia', models.PROTECT, to_field='uuid', db_column='chant_differentia_uuid', related_name='%(class)s_chant_differentia', blank=True, null=True)
    melody = models.TextField(null=True, blank=True)  # Volpiano, stored verbatim
    melody_uuid = models.ForeignKey('Melody', models.SET_NULL, to_field='uuid', db_column='melody_uuid', related_name='%(class)s_melody', blank=True, null=True)


    def calculate_and_save_similarity(self):
        # Calculate similarity and save to the field
        s1 = self.formula.text if self.formula else ''
        s2 = self.formula_text or ''

        #dyftongi
        s1.replace('oe','e')
        s2.replace('oe','e')

        s1.replace('ae','e')
        s2.replace('ae','e')

        s1.replace('y','i')
        s2.replace('y','i')
        

        similarity_levenshtein = distance(s1, s2, weights=(1, 1, 1))

        if self.similarity_levenshtein != similarity_levenshtein:
            self.similarity_levenshtein = similarity_levenshtein
            max_length = max(len(s1), len(s2))
            if max_length != 0:
                self.similarity_levenshtein_percent = 100.0*(1- (self.similarity_levenshtein / max_length))
            else:
                self.similarity_levenshtein_percent = None
                
            self.save(update_fields=['similarity_levenshtein','similarity_levenshtein_percent'])  # Save only the similarity field

    def save(self, *args, **kwargs):
        # Call the superclass's save() method to save the object
        super(Content, self).save(*args, **kwargs)
        
        # Calculate and save similarity after saving the object
        self.calculate_and_save_similarity()


    class Meta:
        #managed = False
        db_table = 'content'
        verbose_name_plural = 'Content'

    def __str__(self):
        txt = self.formula_text
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

class TimeReference(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    time_description = models.CharField(max_length=64)
    century_from = models.IntegerField()
    century_to = models.IntegerField()
    year_from = models.IntegerField()
    year_to = models.IntegerField()
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'time_reference'
        verbose_name_plural = 'Time References'
        constraints = [
            models.UniqueConstraint(fields=['time_description'], name='timereference_time_description_uniq'),
        ]

    def __str__(self):
        txt = self.time_description
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

class LiturgicalGenres(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    title = models.CharField(max_length=128)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'liturgical_genres'
        verbose_name_plural = 'Liturgical Genres'
        constraints = [
            models.UniqueConstraint(fields=['title'], name='liturgicalgenres_title_uniq'),
        ]

    def __str__(self):
        txt = self.title
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

#it is like alternative names for genres
class LiturgicalGenresNames(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    genre_uuid = models.ForeignKey(LiturgicalGenres, models.PROTECT, to_field='uuid', db_column='genre_uuid', null=True, blank=True)
    title = models.CharField(max_length=128)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'liturgical_genres_names'
        verbose_name_plural = 'Liturgical Genres Names'

    def __str__(self):
        txt = self.title
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

class Places(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    longitude = models.FloatField(validators=[MinValueValidator(-180.0), MaxValueValidator(180.0)], blank=True, null=True)
    latitude = models.FloatField(validators=[MinValueValidator(-90.0), MaxValueValidator(90.0)], blank=True, null=True)

    place_type = models.CharField(max_length=32,choices=[("library", "library"),("center", "center"),("scriptory","scriptory"),("multiple","multiple"),("current repository","current repository"),("historical institution","historical institution"),("region","region"),("city","city"),("diocese","diocese")], blank=True, null=True)

    country_today_eng = models.CharField(max_length=64, blank=True, null=True)
    region_today_eng = models.CharField(max_length=64, blank=True, null=True)
    city_today_eng = models.CharField(max_length=64, blank=True, null=True)
    repository_today_eng = models.CharField(max_length=255, blank=True, null=True)

    country_today_local_language = models.CharField(max_length=64, blank=True, null=True)
    region_today_local_language = models.CharField(max_length=64, blank=True, null=True)
    city_today_local_language = models.CharField(max_length=64, blank=True, null=True)
    repository_today_local_language = models.CharField(max_length=255, blank=True, null=True)

    country_historic_eng = models.CharField(max_length=64, blank=True, null=True)
    region_historic_eng = models.CharField(max_length=64, blank=True, null=True)
    city_historic_eng = models.CharField(max_length=64, blank=True, null=True)
    repository_historic_eng = models.CharField(max_length=255, blank=True, null=True)

    country_historic_local_language = models.CharField(max_length=64, blank=True, null=True)
    region_historic_local_language = models.CharField(max_length=64, blank=True, null=True)
    city_historic_local_language = models.CharField(max_length=64, blank=True, null=True)
    repository_historic_local_language = models.CharField(max_length=255, blank=True, null=True)

    country_historic_latin = models.CharField(max_length=64, blank=True, null=True)
    region_historic_latin = models.CharField(max_length=64, blank=True, null=True)
    city_historic_latin = models.CharField(max_length=64, blank=True, null=True)
    repository_historic_latin = models.CharField(max_length=255, blank=True, null=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'places'
        verbose_name_plural = 'Places'

    def __str__(self):
        txt = ''

        if self.country_today_eng is not None:
            txt += self.country_today_eng

        if self.city_today_eng is not None:
            if txt is not None:
                txt += ", "
            txt += self.city_today_eng
        
        if self.repository_today_eng is not None:
            if txt is not None:
                txt += ", "
            txt += self.repository_today_eng

        if txt is None or len(txt)<3:
            txt = self.repository_today_local_language

            if txt is None or len(txt)<3:
                txt = self.repository_historic_eng
            if txt is None or len(txt)<3:
                txt = self.repository_historic_local_language
            if txt is None or len(txt)<3:
                txt = self.repository_historic_latin

            if txt is None or len(txt)<3:
                txt = self.city_today_eng
                if txt is None or len(txt)<3:
                    txt = self.city_today_local_language
                if txt is None or len(txt)<3:
                    txt = self.city_historic_eng
                if txt is None or len(txt)<3:
                    txt = self.city_historic_local_language
                if txt is None or len(txt)<3:
                    txt = self.city_historic_latin

                if txt is None or len(txt)<3:
                    txt = self.region_today_eng
                if txt is None or len(txt)<3:
                    txt = self.region_today_local_language

        if txt is None:
            return "noname"
        if len(txt)>256:
            txt = txt[0:256]
            txt += '(...)'
        return txt
    
class ScriptNames(models.Model):
    name = models.CharField(max_length=128)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'names'
        verbose_name_plural = 'Script Names'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='scriptnames_name_uniq'),
        ]

    def __str__(self):
        txt = self.name
        if txt is None:
            return "noname"

        return txt

class ImproveOurDataEntry(models.Model):
    name = models.CharField(max_length=1024)
    ms_signature = models.CharField(max_length=1024)
    email = models.EmailField(max_length=1024, blank=True, null=True)
    message = models.TextField()

    changes_made = models.BooleanField(null=True, default=False)
    checked_by = models.ForeignKey('Contributors', models.DO_NOTHING, related_name='%(class)s_checked_by', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.ms_signature


DOI_PATTERN = r'^10\.\d{4,9}/\S+$'
_DOI_PREFIX_RE = re.compile(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', re.IGNORECASE)


def normalize_doi(value):
    """Bare DOI ("10.xxxx/suffix") from what people paste: a doi.org URL, "doi:..." or the DOI itself.

    Empty values become None, so the unique constraint never trips on blanks.
    """
    if value is None:
        return None
    value = _DOI_PREFIX_RE.sub('', str(value).strip()).strip()
    return value or None


def doi_url(value):
    doi = normalize_doi(value)
    return f'https://doi.org/{doi}' if doi else None


class Manuscripts(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    name = models.CharField(max_length=255)
    rism_id = models.CharField(max_length=255, blank=True, null=True)
    doi = models.CharField(
        'DOI', max_length=255, blank=True, null=True, unique=True,
        validators=[RegexValidator(DOI_PATTERN, 'Enter a DOI like 10.12345/abc-123 (a https://doi.org/ link is also accepted).')],
        help_text='Digital Object Identifier of this manuscript description, e.g. 10.12345/abc-123.',
    )
    foreign_id = models.CharField(max_length=255, blank=True, null=True)
    contemporary_repository_place_uuid = models.ForeignKey(Places, models.PROTECT, to_field='uuid', db_column='contemporary_repository_place_uuid', blank=True, null=True)
    shelf_mark = models.CharField(max_length=255, blank=True, null=True)
    usuarium_shelfmark = models.CharField(max_length=255, blank=True, null=True)
    liturgical_genre_comment = models.TextField(blank=True, null=True)
    common_name = models.CharField(max_length=255, blank=True, null=True)
    dating_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='dating_uuid', related_name='%(class)s_dating', blank=True, null=True)
    dating_comment = models.TextField(blank=True, null=True)
    place_of_origin_uuid = models.ForeignKey(Places, models.PROTECT, to_field='uuid', db_column='place_of_origin_uuid', related_name='%(class)s_origin', blank=True, null=True)
    place_of_origin_unsure = models.BooleanField(null=True)
    place_of_origin_comment = models.TextField(blank=True, null=True)
    #number_of_parchment_folios = models.IntegerField(blank=True, null=True)
    #number_of_paper_leaves = models.IntegerField(blank=True, null=True)
    #page_size_max_height = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)
    #page_size_max_width = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)
    #parchment_thickness = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)
    main_script_uuid = models.ForeignKey(ScriptNames, models.PROTECT, to_field='uuid', db_column='main_script_uuid', blank=True, null=True)
    how_many_columns_mostly = models.PositiveIntegerField(blank=True, null=True)
    lines_per_page_usually = models.PositiveIntegerField(blank=True, null=True)
    how_many_quires = models.PositiveIntegerField(blank=True, null=True)
    quires_comment = models.TextField(blank=True, null=True)
    foliation_or_pagination = models.CharField(max_length=12,choices=[("FOLIATION", "FOLIATION"),("PAGINATION", "PAGINATION")], blank=True, null=True)
    decorated = models.BooleanField(null=True)
    decoration_comments = models.TextField(blank=True, null=True)
    music_notation = models.BooleanField(null=True)
    music_notation_comments = models.TextField(blank=True, null=True)
    binding_date_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='binding_date_uuid', related_name='%(class)s_binding_date', blank=True, null=True)
    binding_place_uuid = models.ForeignKey(Places, models.PROTECT, to_field='uuid', db_column='binding_place_uuid', related_name='%(class)s_binding_place', blank=True, null=True)
    binding_place_unsure = models.BooleanField(null=True)
    links = models.CharField(max_length=1024, blank=True, null=True)

    additional_url = models.CharField(max_length=1024, null=True, blank=True)
    iiif_manifest_url = models.CharField(max_length=1024, blank=True, null=True)
    #zoteroCollection = models.CharField(max_length=64, blank=True, null=True)
    image = models.ImageField(upload_to='images/', blank=True, null=True)
    thumbnail = models.ImageField(upload_to='images/thumbnails/', blank=True, null=True)

    pdf_url = models.CharField(max_length=1024, blank=True, null=True)

    general_comment = models.TextField(blank=True, null=True)
    form_of_an_item = models.CharField(max_length=2,choices=[("C", "CODEX"),("F", "FRAGMENT"),("P", "PALIMPSEST"),("L", "LOST ITEM")], blank=True, null=True)

    connected_ms = models.TextField(blank=True, null=True)
    where_in_connected_ms = models.TextField(blank=True, null=True)

    display_as_main = models.BooleanField(null=True)
    sync_status = models.CharField(max_length=20, choices=MANUSCRIPT_SYNC_STATUS_CHOICES, default='in_preparation')

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    #rites = models.OneToOneField('Rites', on_delete=models.CASCADE)
    #rites = models.ForeignKey('Rites', models.DO_NOTHING, related_name='+')

    class Meta:
        #managed = False
        db_table = 'manuscripts'
        verbose_name_plural = 'Manuscripts'
        constraints = [
            models.UniqueConstraint(fields=['uuid'], name='uq_manuscripts_uuid'),
        ]

    def __str__(self):
        txt = self.name
        if self.rism_id:
            txt = self.rism_id + ' ' + self.name

        if txt is None:
            return "noname"
        if len(txt)>60:
            txt = txt[0:60]
            txt += '(...)'
        return txt

    def get_material(self):
        """
        FOR TEI 
        Determines the material type for the manuscript based on all Quires.
        Returns 'chart' if all are paper, 'perg' if all are parchment, and 'mixed' otherwise.
        """
        quire_materials = self.ms_quires.values_list('material', flat=True)

        if all(material == 'paper' for material in quire_materials):
            return 'chart'  # All paper
        elif all(material == 'parchment' for material in quire_materials):
            return 'perg'  # All parchment
        else:
            return 'mixed'  # Mixed materials

    def generate_thumbnail(self, save=True):
        """
        Generate a 300px thumbnail (longer side).
        Works with RGB, RGBA, PNG, CMYK, etc.
        Automatically creates thumbnail directory.
        """
        if not self.image:
            return

        if self.thumbnail and not save:
            return

        try:
            img = PILImage.open(self.image.path)

            # Convert problematic modes to RGB
            if img.mode in ("RGBA", "LA", "P"):   # P = palette (often from GIF/PNG)
                # For transparent PNGs: paste on white background
                if img.mode in ("RGBA", "LA"):
                    background = PILImage.new("RGB", img.size, (255, 255, 255))
                    if img.mode == "RGBA":
                        background.paste(img, mask=img.split()[-1])  # use alpha channel
                    else:
                        background.paste(img)
                    img = background
                else:
                    img = img.convert("RGB")
            elif img.mode == "CMYK":
                img = img.convert("RGB")
            elif img.mode != "RGB":
                img = img.convert("RGB")

            # Resize
            img.thumbnail((300, 300), PILImage.Resampling.LANCZOS)

            # Save as JPEG in memory
            thumb_io = BytesIO()
            img.save(thumb_io, format='JPEG', quality=92, optimize=True)
            thumb_io.seek(0)

            # Ensure directory exists
            thumbnail_dir = os.path.join(settings.MEDIA_ROOT, 'images', 'thumbnails')
            os.makedirs(thumbnail_dir, exist_ok=True)

            # Save to model
            filename = f"thumb_{os.path.basename(self.image.name).rsplit('.', 1)[0]}.jpg"
            self.thumbnail.save(filename, File(thumb_io), save=save)

        except Exception as e:
            print(f"Warning: Failed to generate thumbnail for Manuscript {self.pk}: {e}")

    def save(self, *args, **kwargs):
        """
        Override save to generate thumbnail after the full image is saved.
        We use a flag to prevent infinite recursion.
        """
        self.doi = normalize_doi(self.doi)

        is_new_image = self.image and (not self.pk or 
                     Manuscripts.objects.filter(pk=self.pk, image=self.image).exists() == False)

        super().save(*args, **kwargs)  # Save full image first

        # Only generate thumbnail if image exists and it's new or changed
        if self.image and (not self.thumbnail or is_new_image):
            # Temporarily disable save inside generate_thumbnail to avoid loop
            self.generate_thumbnail(save=True)

                
class Projects(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    name = models.CharField(max_length=64, default="Project Name")
    icon = models.URLField(max_length=500, null=True, blank=True)
    project_url = models.URLField(max_length=500, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        verbose_name_plural = 'Projects'
        constraints = [
            models.UniqueConstraint(fields=['uuid'], name='uq_projects_uuid'),
            models.UniqueConstraint(fields=['name'], name='projects_name_uniq'),
        ]

    def __str__(self): 
        return self.name


class MSProjects(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_projects', null=True, blank=True)
    project_uuid = models.ForeignKey(Projects, models.PROTECT, to_field='uuid', db_column='project_uuid', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        verbose_name_plural = 'Manuscript Projects'


class Image(models.Model):
    """Gallery Image attached to a Manuscript.

    Fields:
    - name: optional human-readable name
    - manuscript: FK to Manuscripts (one manuscript -> many images)
    - image: original uploaded image
    - thumbnail: generated thumbnail JPEG
    """
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey('Manuscripts', models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='images', null=True, blank=True)
    name = models.CharField(max_length=255, blank=True, null=True)
    image = models.ImageField(upload_to='images/gallery/', blank=True, null=True)
    thumbnail = models.ImageField(upload_to='images/thumbnails/', blank=True, null=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'images'
        verbose_name_plural = 'Images'

    def __str__(self):
        return self.name or (self.image.name if self.image else f"Image {self.pk}")

    def generate_thumbnail(self, save=True):
        """Generate a 300px thumbnail for the image and save it to self.thumbnail.

        Logic mirrors existing Manuscripts.generate_thumbnail behaviour and writes
        a JPEG thumbnail into MEDIA_ROOT/images/thumbnails.
        """
        if not self.image:
            return

        if self.thumbnail and not save:
            return

        try:
            img = PILImage.open(self.image.path)

            # Normalize modes
            if img.mode in ("RGBA", "LA", "P"):
                if img.mode in ("RGBA", "LA"):
                    background = PILImage.new("RGB", img.size, (255, 255, 255))
                    if img.mode == "RGBA":
                        background.paste(img, mask=img.split()[-1])
                    else:
                        background.paste(img)
                    img = background
                else:
                    img = img.convert("RGB")
            elif img.mode == "CMYK":
                img = img.convert("RGB")
            elif img.mode != "RGB":
                img = img.convert("RGB")

            img.thumbnail((300, 300), PILImage.Resampling.LANCZOS)

            thumb_io = BytesIO()
            img.save(thumb_io, format='JPEG', quality=92, optimize=True)
            thumb_io.seek(0)
            
            # Use self.image.name to derive filename but be careful about paths
            name_part = os.path.basename(self.image.name)
            if '.' in name_part:
                name_part = name_part.rsplit('.', 1)[0]
                
            filename = f"thumb_{name_part}.jpg"
            
            # We must use save=False in save method to avoid recursion if called from save
            self.thumbnail.save(filename, File(thumb_io), save=False)
            if save:
                super(Image, self).save(update_fields=['thumbnail'])

        except Exception as e:
            print(f"Warning: Failed to generate thumbnail for Image {self.pk}: {e}")

    def save(self, *args, **kwargs):
        """Override save to generate thumbnail after saving the original image."""
        is_new_image = self.image and (not self.pk or
                                       Image.objects.filter(pk=self.pk, image=self.image).exists() == False)

        super().save(*args, **kwargs)

        if self.image and (not self.thumbnail or is_new_image):
            # generate and save thumbnail
            self.generate_thumbnail(save=True)

class Clla(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_clla', null=True, blank=True)

    clla_no = models.CharField(max_length=255, blank=True, null=True)
    liturgical_genre = models.CharField(max_length=512, blank=True, null=True)
    dating_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='dating_uuid', related_name='%(class)s_dating', blank=True, null=True)
    dating_comment = models.TextField(blank=True, null=True)
    #provenance = models.ForeignKey(Places, models.DO_NOTHING, related_name='%(class)s_provenance', blank=True, null=True)
    provenance = models.CharField(max_length=512, blank=True, null=True)
    provenance_comment = models.TextField(blank=True, null=True)
    comment = models.TextField(blank=True, null=True)

    authors = models.CharField(max_length=128, blank=True, default="Klaus Gamber", null=True)
    data_contributor  = models.CharField(max_length=512, default="Quirin Rosenberger", blank=True, null=True)
    entry_date = models.DateTimeField(auto_now=True)


    class Meta:
        #managed = False
        verbose_name_plural = 'CLLA'

    def __str__(self): 
        txt = str(self.clla_no)
        if txt is None:
            return "noname"
        return txt

class Layouts(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_layouts', null=True, blank=True)
    name = models.CharField(max_length=32, blank=True, null=True)
    where_in_ms_from = models.CharField(max_length=32, default="")
    where_in_ms_to = models.CharField(max_length=32, null=True, blank=True, default="")
    digital_page_number = models.PositiveIntegerField(null=True, blank=True)

    how_many_columns = models.PositiveIntegerField(blank=True, null=True)
    lines_per_page_maximum = models.PositiveIntegerField(blank=True, null=True)
    lines_per_page_minimum = models.PositiveIntegerField(blank=True, null=True)
    written_space_height_max = models.PositiveIntegerField(blank=True, null=True)
    written_space_width_max = models.PositiveIntegerField(blank=True, null=True)
    #https://manual.mmfc.be/p/MMFC:Lists/Layout_characteristics
    ruling_method = models.CharField(max_length=16,choices=[("blind-point", "blind-point"),("board", "board"),("ink", "ink"),("lead-point", "lead-point"),("rake", "rake"),("rake-lead", "rake (lead-point)"),("rake-ink", "rake (ink)"),("rake-lead-ink", "rake (lead-point and ink)")], blank=True, null=True)
    written_above_the_top_line = models.BooleanField(null=True)
    pricking = models.CharField(max_length=10,choices=[("yes", "yes"),("no", "no"),("partially", "partially")], blank=True, null=True)
    distance_between_horizontal_ruling = models.CharField(max_length=255, blank=True, null=True)
    distance_between_vertical_ruling = models.CharField(max_length=255, blank=True, null=True)


    layout_links = models.CharField(max_length=1024, blank=True, null=True)
    graph_img = models.ImageField(upload_to='images/', blank=True, null=True)

    comments = models.TextField(blank=True, null=True)


    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'layouts'
        verbose_name_plural = 'Layouts'

    def __str__(self): 
        txt = str(self.manuscript) +" (" + str(self.id) + ")"
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

class Codicology(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_codicology', null=True, blank=True)
    
    #should be visible in main manuscript description too:
    number_of_parchment_folios = models.IntegerField(blank=True, null=True)
    number_of_paper_leaves = models.IntegerField(blank=True, null=True)
    page_size_max_height = models.PositiveIntegerField(blank=True, null=True)
    page_size_max_width = models.PositiveIntegerField(blank=True, null=True)
    parchment_thickness_min = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)
    parchment_thickness_max = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)

    #based on https://scribes.lochac.sca.org/articles/parchment.htm
    parchment_colour_uuid = models.ForeignKey('Colours', models.PROTECT, to_field='uuid', db_column='parchment_colour_uuid', related_name='parchment_colour', blank=True, null=True)

    #models.CharField(max_length=12,choices=[("white", "white"),("purple", "purple"),("indigo", "indigo"),("green", "green"),("red", "red"),("peach", "peach")], blank=True, null=True)
    parchment_comment = models.TextField(blank=True, null=True)
    paper_size_max_height = models.PositiveIntegerField(blank=True, null=True)
    paper_size_max_width = models.PositiveIntegerField(blank=True, null=True)
    watermarks = models.BooleanField(null=True)
    foliation_comment = models.TextField(blank=True, null=True)
    #layout and layout links visible in visualization:
    #layout_links = models.CharField(max_length=1024, blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)


    class Meta:
        #managed = False
        db_table = 'codicology'
        verbose_name_plural = 'Codicology and Paleography'

    def __str__(self): 
        txt = str(self.manuscript)
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt


class Quires(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_quires', null=True, blank=True)

    sequence_of_the_quire = models.PositiveIntegerField()
    #http://leksykon.oprawoznawczy.ukw.edu.pl/index.php/Sk%C5%82adka
    type_of_the_quire = models.CharField(max_length=12,choices=[("bifolium", "bifolium"),("binion", "binion"),("ternion", "ternion"),("quaternion", "quaternion"),("quinternion", "quinternion"),("seksternion", "seksternion"),("septernion", "septernion"),("okternion", "okternion")])
    where_in_ms_from = models.CharField(max_length=32, default="")
    where_in_ms_to = models.CharField(max_length=32, null=True, blank=True, default="")
    digital_page_number = models.PositiveIntegerField(null=True, blank=True)
    
    graph_img = models.ImageField(upload_to='images/', blank=True, null=True)
    material = models.CharField(max_length=10,choices=[("parchment", "parchment"),("paper", "paper quire")], blank=True, null=True)

    comment = models.TextField(blank=True, null=True)
    
    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'quires'
        verbose_name_plural = 'Quires'

    def __str__(self): 
        txt = str(self.manuscript) + ' ('+ str(self.sequence_of_the_quire) + ')'
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt


class Watermarks(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    name = models.CharField(max_length=255)
    external_id = models.IntegerField(blank=True, null=True)
    watermark_img = models.ImageField(upload_to='images/', blank=True, null=True)
    comment = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'watermarks'
        verbose_name_plural = 'Watermarks'

    def __str__(self): 
        txt = self.name
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

class MusicNotationNames(models.Model):
    name = models.CharField(max_length=50)
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'music_notation_names'
        verbose_name_plural = 'Music Notation Names'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='musicnotationnames_name_uniq'),
        ]

    def __str__(self): 
        txt = self.name
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt 

class ManuscriptMusicNotations(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_music_notation', null=True, blank=True)

    music_notation_name_uuid = models.ForeignKey(MusicNotationNames, models.PROTECT, to_field='uuid', db_column='music_notation_name_uuid', null=True, blank=True)
    sequence_in_ms = models.PositiveIntegerField()
    where_in_ms_from = models.CharField(max_length=32, default="")
    where_in_ms_to = models.CharField(max_length=32, null=True, blank=True, default="")
    digital_page_number = models.PositiveIntegerField(null=True, blank=True)

    dating_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='dating_uuid', blank=True, null=True)
    original = models.BooleanField(null=True)
    on_lines = models.BooleanField(null=True)
    music_custos = models.BooleanField(null=True)
    number_of_lines = models.PositiveIntegerField(blank=True,null=True)
    comment = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'manuscript_music_notations'
        verbose_name_plural = 'Manuscript Music Notations'

    def __str__(self): 
        txt = str(self.manuscript) + ' / ' + str(self.music_notation_name)
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt 


class Origins(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_origins', null=True, blank=True)

    origins_date_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='origins_date_uuid', blank=True, null=True)
    origins_place_uuid = models.ForeignKey(Places, models.PROTECT, to_field='uuid', db_column='origins_place_uuid', null=True, blank=True)
    unsure = models.BooleanField(null=True)
    origins_comment = models.TextField(blank=True, null=True)
    provenance_comments = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'origins'
        verbose_name_plural = 'Origins and Datings'

    def __str__(self): 
        txt = str(self.manuscript) + ' / ' + str(self.origins_date) + ' / ' + str(self.origins_place)
        return txt 


class Provenance(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    #MANUSCRIPT ID	DATE FROM	DATE TO	PLACE	TIMELINE SEQUENCE	COMMENTS
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_provenance', null=True, blank=True)

    date_from_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='date_from_uuid', related_name='provenance_from', blank=True, null=True)
    date_to_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='date_to_uuid', related_name='provenance_to', blank=True, null=True)
    
    place_uuid = models.ForeignKey(Places, models.PROTECT, to_field='uuid', db_column='place_uuid', null=True, blank=True)
    unsure = models.BooleanField(null=True)

    timeline_sequence = models.PositiveIntegerField()

    comment = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'provenance'
        verbose_name_plural = 'Provenance'

    def __str__(self): 
        txt = str(self.manuscript) + ' / ' + str(self.date_from) + '-' + str(self.date_to) + ' / ' + str(self.place)
        return txt 

class BindingTypes(models.Model):
    name = models.CharField(max_length=64) 
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'binding_types'
        verbose_name_plural = 'Binding Types'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='bindingtypes_name_uniq'),
        ]

    def __str__(self): 
        return self.name

class BindingStyles(models.Model):
    name = models.CharField(max_length=64) 
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'binding_styles'
        verbose_name_plural = 'Binding Styles'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='bindingstyles_name_uniq'),
        ]

    def __str__(self): 
        return self.name
#######
class BindingMaterials(models.Model):
    name = models.CharField(max_length=64) 
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'binding_materials'
        verbose_name_plural = 'Binding Materials'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='bindingmaterials_name_uniq'),
        ]

    def __str__(self): 
        return self.name

# []TODO sprawdzić wszędzie gdzie jest models czy nie warto zrobić CASCADE! 
class ManuscriptBindingMaterials(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_binding_materials', null=True, blank=True)
    material_uuid = models.ForeignKey(BindingMaterials, models.CASCADE, to_field='uuid', db_column='material_uuid', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'manuscript_binding_materials'
        verbose_name_plural = 'Manuscript Binding Materials'

    def __str__(self): 
        return str(self.manuscript)  + '/' + str(self.material)


class BindingDecorationTypes(models.Model):
    name = models.CharField(max_length=64) 
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'binding_decoration_types'
        verbose_name_plural = 'Binding Decoration Types'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='bindingdecorationtypes_name_uniq'),
        ]

    def __str__(self): 
        return self.name

class ManuscriptBindingDecorations(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_binding_decorations', null=True, blank=True)
    decoration_uuid = models.ForeignKey(BindingDecorationTypes, models.CASCADE, to_field='uuid', db_column='decoration_uuid', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'manuscript_binding_decorations'
        verbose_name_plural = 'Manuscript Binding Decorations'

    def __str__(self): 
        return str(self.manuscript)  + '/' + str(self.decoration)

class BindingComponents(models.Model):
    name = models.CharField(max_length=64) 
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'binding_components'
        verbose_name_plural = 'Binding Components'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='bindingcomponents_name_uniq'),
        ]

    def __str__(self): 
        return self.name

class ManuscriptBindingComponents(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_binding_components', null=True, blank=True)
    component_uuid = models.ForeignKey(BindingComponents, models.CASCADE, to_field='uuid', db_column='component_uuid', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'manuscript_binding_components'
        verbose_name_plural = 'Manuscript Binding Components'

    def __str__(self): 
        return str(self.manuscript)  + '/' + str(self.component)

class Binding(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_binding', null=True, blank=True)

    max_height = models.PositiveIntegerField(blank=True, null=True)
    max_width = models.PositiveIntegerField(blank=True, null=True)
    block_max = models.PositiveIntegerField(blank=True, null=True)
    date_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='date_uuid', blank=True, null=True)
    place_of_origin_uuid = models.ForeignKey(Places, models.PROTECT, to_field='uuid', db_column='place_of_origin_uuid', blank=True, null=True)
    type_of_binding_uuid = models.ForeignKey(BindingTypes, models.PROTECT, to_field='uuid', db_column='type_of_binding_uuid', null=True, blank=True)
    style_of_binding_uuid = models.ForeignKey(BindingStyles, models.PROTECT, to_field='uuid', db_column='style_of_binding_uuid', null=True, blank=True)
    category = models.CharField(max_length=12,choices=[("original", "original"),("early", "early modern"),("historical", "historical rebinding"),("conservation", "conservation binding"),("restored", "restored binding")], blank=True, null=True)

    #materials #many-to-one
    #type of decoration #many-to-one
    decoration_comment = models.TextField(blank=True, null=True)
    general_comments = models.TextField(blank=True, null=True)
    characteristic_of_components = models.TextField(blank=True, null=True)

    #MANUSCRIPT ID		TYPE OF BINDING	STYLE OF BINDING
    #DECORATION COMMENT	GENERAL COMMENTS

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        #managed = False
        db_table = 'bindings'
        verbose_name_plural = 'Bindings'

    def __str__(self): 
        txt = str(self.manuscript) + ' binding ' + str(self.id)
        return txt 


class Hands(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    rism = models.CharField(max_length=50,blank=True, null=True)
    dating_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='dating_uuid', blank=True, null=True)
    name = models.CharField(max_length=64,blank=True, null=True)
    is_identified = models.BooleanField(null=True)
    version = models.PositiveIntegerField(default=1)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hands'
        verbose_name_plural = 'Hands'

    def __str__(self): 
        txt = self.name
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt


class ManuscriptHands(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_hands', null=True, blank=True)

    hand_uuid = models.ForeignKey(Hands, models.PROTECT, to_field='uuid', db_column='hand_uuid', null=True, blank=True)
    script_name_uuid = models.ForeignKey(ScriptNames, models.PROTECT, to_field='uuid', db_column='script_name_uuid', null=True, blank=True)
    hand_name_in_ms = models.CharField(max_length=255, blank=True, null=True)
    sequence_in_ms = models.PositiveIntegerField()
    where_in_ms_from = models.CharField(max_length=32, default="")
    where_in_ms_to = models.CharField(max_length=32, null=True, blank=True, default="")
    digital_page_number = models.PositiveIntegerField(null=True, blank=True)

    is_range_interrupted = models.BooleanField(default=False)
    is_medieval = models.BooleanField(null=True)
    is_main_text = models.BooleanField(null=True)
    dating_uuid = models.ForeignKey(TimeReference, models.PROTECT, to_field='uuid', db_column='dating_uuid', blank=True, null=True)

    comment = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor_uuid = models.ForeignKey('Contributors', models.PROTECT, to_field='uuid', db_column='data_contributor_uuid', related_name='%(class)s_contributors', null=True, blank=True)

    class Meta:
        db_table = 'manuscript_hands'
        verbose_name_plural = 'Manuscript Hands'

    def __str__(self): 
        txt = str(self.manuscript) + ' / ' + str(self.hand)+ ' / ' + str(self.sequence_in_ms)
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

class ManuscriptWatermarks(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_watermarks', null=True, blank=True)

    watermark_uuid = models.ForeignKey(Watermarks, models.PROTECT, to_field='uuid', db_column='watermark_uuid', null=True, blank=True)
    where_in_manuscript = models.CharField(max_length=255)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'manuscript_watermarks'
        verbose_name_plural = 'Manuscript Watermarks'

    def __str__(self): 
        txt = str(self.manuscript) + ' / ' + str(self.watermark)
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt


class Traditions(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    name = models.CharField(max_length=100)
    color_rgb = models.CharField(max_length=8, blank=True, null=True)
    genre_uuid = models.ForeignKey(LiturgicalGenres, models.PROTECT, to_field='uuid', db_column='genre_uuid', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'traditions'
        verbose_name_plural = 'Traditions'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='traditions_name_uniq'),
        ]

    def __str__(self): 
        return self.name

class Formulas(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    co_no = models.CharField(max_length=50)
    text = models.TextField(blank=True, null=True)
    tradition = models.ManyToManyField('Traditions', related_name='%(class)s_traditions', blank=True)
    translation_en = models.TextField(blank=True, null=True)
    translation_pl = models.TextField(blank=True, null=True)
    entry_date = models.DateTimeField(auto_now=True)


    class Meta:
        #managed = False
        db_table = 'formulas'
        verbose_name_plural = 'Formulas'

    def __str__(self): 
        txt = self.text
        if txt is None:
            return "noname"
        #if len(txt)>90:
        #    txt = txt[0:90]
        #    txt += '(...)'
        return txt


class ManuscriptGenres(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    manuscript_uuid = models.ForeignKey(Manuscripts, models.SET_NULL, to_field='uuid', db_column='manuscript_uuid', related_name='ms_genres', null=True, blank=True)

    genre_uuid = models.ForeignKey(LiturgicalGenres, models.PROTECT, to_field='uuid', db_column='genre_uuid', related_name='+', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'manuscript_genres'
        verbose_name_plural = 'Manuscript Genres'

    def __str__(self):
        txt = str(self.manuscript_uuid) + ' to '+ str(self.genre_uuid)
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt

class RiteNames(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)

    name = models.CharField(max_length=128, unique=True)
    english_translation = models.CharField(max_length=512, blank=True, null=True)
    section_uuid = models.ForeignKey('Sections', models.PROTECT, to_field='uuid', db_column='section_uuid', blank=True, null=True)
    votive = models.BooleanField(null=True)
    ceremony_uuid = models.ForeignKey('Ceremony', models.PROTECT, to_field='uuid', db_column='ceremony_uuid', blank=True, null=True)
    # Cantus Index feast code, e.g. "14032100" or a temporary "temp0004". Unique when set;
    # blank is stored as NULL so any number of rites can be without one.
    cantus_feast_code = models.CharField(max_length=32, unique=True, null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        #managed = False
        db_table = 'rite_names'
        verbose_name_plural = 'Rite Names Standarized'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='ritenames_name_uniq'),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.cantus_feast_code is not None:
            self.cantus_feast_code = self.cantus_feast_code.strip() or None
        super().save(*args, **kwargs)



"""
class Rites(models.Model):
    manuscript = models.ForeignKey(Manuscripts, models.DO_NOTHING, related_name='ms_rites')
    rubric_name_standarized = models.ForeignKey(RiteNames, models.DO_NOTHING, null=True, blank=True)
    rubric_sequence = models.IntegerField() #feast/rite
    rubric_name_from_ms = models.CharField(max_length=255, null=True, blank=True)
    proper_texts = models.BooleanField(null=True, blank=True)

    entry_date = models.DateTimeField(auto_now=True)
    authors = models.ManyToManyField('Contributors', related_name='%(class)s_authors', blank=True)
    data_contributor = models.ForeignKey('Contributors', models.DO_NOTHING, related_name='%(class)s_contributors', null=True, blank=True)

    #To inherit from formulas:
    #folio_starting
    #folio_ending
    #pagination_starting
    #pagination_ending
    #original_or_added = models.IntegerField(blank=True, null=True)

    #delete:
    #century = models.IntegerField(blank=True, null=True)
    #ceremony_date_id = models.DateField(blank=True, null=True)
    #ceremony_id = models.IntegerField(blank=True, null=True)
    #ceremony_date_name = models.IntegerField(blank=True, null=True)

    class Meta:
        #managed = False
        db_table = 'rites'
        verbose_name_plural = 'Rites'

    def __str__(self):
        txt = self.rubric_name_from_ms
        if txt is None:
            return "noname"
        if len(txt)>30:
            txt = txt[0:30]
            txt += '(...)'
        return txt
"""

### NOWE from USUARIUM ###

# Column A
class Type(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=8, unique=True)#max 28
    name = models.CharField(max_length=16, unique=True)#max 65
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "("+self.short_name + ") " + self.name

    class Meta:
        #managed = False
        db_table = 'type'
        verbose_name_plural = 'Types'
        constraints = [
            models.UniqueConstraint(fields=['short_name'], name='type_short_name_uniq'),
            models.UniqueConstraint(fields=['name'], name='type_name_uniq'),
        ]


# Column C
class SeasonMonth(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=4, unique=True)#max 28
    name = models.CharField(max_length=30, unique=True)#max 65
    kind = models.CharField(max_length=12,choices=[("S", "season"),("M", "month")], blank=True, null=True)
    types = models.ManyToManyField('Type', related_name='%(class)s_types', blank=True)
    entry_date = models.DateTimeField(auto_now=True)


    def __str__(self):
        season_or_month = '['+self.kind+']'
        return season_or_month+" ("+ self.short_name + ") " + self.name

    class Meta:
        #managed = False
        db_table = 'season_month'
        verbose_name_plural = 'Seasons/Months'
        constraints = [
            models.UniqueConstraint(fields=['short_name'], name='seasonmonth_short_name_uniq'),
            models.UniqueConstraint(fields=['name'], name='seasonmonth_name_uniq'),
        ]

# Column D
class Week(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=4, unique=True)#max 28
    name = models.CharField(max_length=75, unique=True)#max 65
    types = models.ManyToManyField('Type', related_name='%(class)s_types', blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.short_name + " " + self.name

    class Meta:
        #managed = False
        db_table = 'week'
        verbose_name_plural = 'Weeks'
        constraints = [
            models.UniqueConstraint(fields=['short_name'], name='week_short_name_uniq'),
            models.UniqueConstraint(fields=['name'], name='week_name_uniq'),
        ]

# Column E
class Day(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    part = models.CharField(max_length=2,choices=[("T", "temporal"),("S", "sanctoral")], blank=True, null=True)
    short_name = models.CharField(max_length=4, unique=True)#max 28
    name = models.CharField(max_length=65, unique=True)#max 65
    types = models.ManyToManyField('Type', related_name='%(class)s_types', blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.short_name + " " + self.name

    class Meta:
        #managed = False
        db_table = 'day'
        verbose_name_plural = 'Days'
        constraints = [
            models.UniqueConstraint(fields=['short_name'], name='day_short_name_uniq'),
            models.UniqueConstraint(fields=['name'], name='day_name_uniq'),
        ]


# Column H
class ChantMode(models.Model):
    """Cantus mode codes: 1-8, ? (undetermined), * (no notation), r, M, with T/S/? suffixes."""
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=8, unique=True)
    name = models.CharField(max_length=128)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.short_name

    class Meta:
        db_table = 'chant_mode'
        verbose_name_plural = 'Chant modes'


class Melody(models.Model):
    """A copy of one Cantus Index melody (Volpiano), identified by its Cantus melody id.

    CC BY-NC-SA 4.0, Cantus Index; Volpiano font (c) fawe, courtesy of D. Hiley and the University of Regensburg.
    """
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    melody_id = models.CharField(max_length=32, unique=True)  # Cantus melody id, e.g. "a00820m1"
    volpiano = models.TextField(blank=True, default='')
    cantus_id = models.CharField(max_length=32, null=True, blank=True, db_index=True)
    genre = models.CharField(max_length=32, null=True, blank=True)
    mode = models.CharField(max_length=32, null=True, blank=True)  # Cantus value, not checked against ChantMode
    source = models.TextField(null=True, blank=True)  # manuscript siglum or description of the source
    source_url = models.URLField(null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.melody_id

    class Meta:
        db_table = 'melody'
        verbose_name_plural = 'Melodies'


class ChantDifferentia(models.Model):
    """An entry of the Differentiae Database (Rebecca Shaw), CC BY-NC-SA 4.0 — not our licence."""
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=16, unique=True)  # Differentia ID, e.g. "118a"
    chant_mode_uuid = models.ForeignKey('ChantMode', models.PROTECT, to_field='uuid', db_column='chant_mode_uuid', related_name='differentiae', blank=True, null=True)
    other_mode = models.CharField(max_length=32, blank=True, default='')
    melodic_transcription = models.CharField(max_length=128, blank=True, default='')  # Volpiano
    saeculorum = models.CharField(max_length=64, blank=True, default='')
    amen = models.CharField(max_length=64, blank=True, default='')
    source_url = models.URLField(blank=True, default='')
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.short_name

    class Meta:
        db_table = 'chant_differentia'
        verbose_name_plural = 'Chant differentiae'


class MassHour(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=4, unique=True)#max 28
    name = models.CharField(max_length=80, unique=True)#max 65
    type_uuid = models.ForeignKey('Type', models.PROTECT, to_field='uuid', db_column='type_uuid', blank=True, null=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.short_name + " " + self.name

    class Meta:
        #managed = False
        db_table = 'mass_hour'
        verbose_name_plural = 'Mass/Hours'
        constraints = [
            models.UniqueConstraint(fields=['short_name'], name='masshour_short_name_uniq'),
            models.UniqueConstraint(fields=['name'], name='masshour_name_uniq'),
        ]

# Column L
class Layer(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=4, unique=True)#max 28
    name = models.CharField(max_length=30, unique=True)#max 65
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.short_name + " " + self.name

    class Meta:
        #managed = False
        db_table = 'layer'
        verbose_name_plural = 'Layers'
        constraints = [
            models.UniqueConstraint(fields=['short_name'], name='layer_short_name_uniq'),
            models.UniqueConstraint(fields=['name'], name='layer_name_uniq'),
        ]

# Column I
class Genre(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    short_name = models.CharField(max_length=28, unique=True)#max 28
    name = models.CharField(max_length=100, unique=True)#max 65
    types = models.ManyToManyField('Type', related_name='%(class)s_types', blank=True)
    layers = models.ManyToManyField('Layer', related_name='%(class)s_layers', blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "("+self.short_name + ") " + self.name

    class Meta:
        #managed = False
        db_table = 'genre'
        verbose_name_plural = 'Genres'
        constraints = [
            models.UniqueConstraint(fields=['short_name'], name='genre_short_name_uniq'),
            models.UniqueConstraint(fields=['name'], name='genre_name_uniq'),
        ]


class Topic(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    name = models.CharField(max_length=64, blank=True, null=True)
    section_uuid = models.ForeignKey('Sections', models.PROTECT, to_field='uuid', db_column='section_uuid', blank=True, null=True)
    votive = models.BooleanField(null=True)
    parent_uuid = models.ForeignKey('self', models.CASCADE, to_field='uuid', db_column='parent_uuid', blank=True, null=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name or "Unnamed Topic"

    class Meta:
        db_table = 'topic'
        verbose_name = "Topic"
        verbose_name_plural = "Topics"
        constraints = [
            models.UniqueConstraint(fields=['name'], name='topic_name_uniq'),
        ]

# Column I
class Ceremony(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    name = models.CharField(max_length=40, blank=True, null=True)
    latin_keywords = models.CharField(max_length=400, blank=True)
    short_description = models.TextField(blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name or "Unnamed Ceremony"

    class Meta:
        db_table = 'ceremony'
        verbose_name = "Ceremony"
        verbose_name_plural = "Ceremonies"
        constraints = [
            models.UniqueConstraint(fields=['name'], name='ceremony_name_uniq'),
        ]


class ContentTopic(models.Model):
    uuid = models.UUIDField(db_index=True, null=True, blank=True)
    content_uuid = models.ForeignKey('Content', models.CASCADE, to_field='uuid', db_column='content_uuid', related_name='content_topics', null=True, blank=True)
    topic_uuid = models.ForeignKey('Topic', models.CASCADE, to_field='uuid', db_column='topic_uuid', related_name='topic_contents', null=True, blank=True)
    entry_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.content} - {self.topic}"

    class Meta:
        db_table = 'content_topics'
        verbose_name = "Content Topic"
        verbose_name_plural = "Content Topics"


class TextStandarization(models.Model):
    uuid = models.UUIDField(db_index=True, unique=True, null=True, blank=True)
    usu_id = models.CharField(max_length=10, blank=True, null=True)
    cantus_id = models.CharField(max_length=10, blank=True, null=True)
    co_no = models.CharField(max_length=10, blank=True, null=True)
    formula_uuid = models.ForeignKey(Formulas, models.PROTECT, to_field='uuid', db_column='formula_uuid', blank=True, null=True)

    standard_incipit = models.CharField(max_length=64, blank=True, null=True)
    standard_full_text = models.TextField(blank=True, null=True)

    entry_date = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['usu_id'], name='textstandarization_usu_id_uniq'),
            models.UniqueConstraint(fields=['standard_incipit'], name='textstandarization_standard_incipit_uniq'),
        ]


UUID_RELATION_COMPAT_ALIASES = {
    DecorationTypes: {
        'parent_type': 'parent_type_uuid',
    },
    Colours: {
        'parent_colour': 'parent_colour_uuid',
    },
    Calendar: {
        'manuscript': 'manuscript_uuid',
        'rubric_name_standarized': 'rubric_name_standarized_uuid',
        'content': 'content_uuid',
        'feast_rank': 'feast_rank_uuid',
        'date_of_the_addition': 'date_of_the_addition_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    DecorationSubjects: {
        'decoration': 'decoration_uuid',
        'subject': 'subject_uuid',
    },
    DecorationColours: {
        'decoration': 'decoration_uuid',
        'colour': 'colour_uuid',
    },
    DecorationCharacteristics: {
        'decoration': 'decoration_uuid',
        'characteristics': 'characteristics_uuid',
    },
    Decoration: {
        'manuscript': 'manuscript_uuid',
        'date_of_the_addition': 'date_of_the_addition_uuid',
        'content': 'content_uuid',
        'calendar': 'calendar_uuid',
        'decoration_type': 'decoration_type_uuid',
        'decoration_subtype': 'decoration_subtype_uuid',
        'technique': 'technique_uuid',
        'rubric_name_standarized': 'rubric_name_standarized_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    ManuscriptBibliography: {
        'bibliography': 'bibliography_uuid',
        'manuscript': 'manuscript_uuid',
    },
    Condition: {
        'manuscript': 'manuscript_uuid',
        'conservation_date': 'conservation_date_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    EditionContent: {
        'bibliography': 'bibliography_uuid',
        'formula': 'formula_uuid',
        'rubric_name_standarized': 'rubric_name_standarized_uuid',
        'function': 'function_uuid',
        'subfunction': 'subfunction_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    Sections: {
        'parent_section': 'parent_section_uuid',
    },
    ContentFunctions: {
        'parent_function': 'parent_function_uuid',
    },
    Content: {
        'manuscript': 'manuscript_uuid',
        'formula': 'formula_uuid',
        'rubric': 'rubric_uuid',
        'liturgical_genre': 'liturgical_genre_uuid',
        'quire': 'quire_uuid',
        'section': 'section_uuid',
        'subsection': 'subsection_uuid',
        'music_notation': 'music_notation_uuid',
        'function': 'function_uuid',
        'subfunction': 'subfunction_uuid',
        'data_contributor': 'data_contributor_uuid',
        'edition_index': 'edition_index_uuid',
        'text_standarization': 'text_standarization_uuid',
        'layer': 'layer_uuid',
        'mass_hour': 'mass_hour_uuid',
        'genre': 'genre_uuid',
        'season_month': 'season_month_uuid',
        'week': 'week_uuid',
        'day': 'day_uuid',
        'chant_mode': 'chant_mode_uuid',
        'chant_differentia': 'chant_differentia_uuid',
    },
    LiturgicalGenresNames: {
        'genre': 'genre_uuid',
    },
    Manuscripts: {
        'contemporary_repository_place': 'contemporary_repository_place_uuid',
        'dating': 'dating_uuid',
        'place_of_origin': 'place_of_origin_uuid',
        'main_script': 'main_script_uuid',
        'binding_date': 'binding_date_uuid',
        'binding_place': 'binding_place_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    MSProjects: {
        'manuscript': 'manuscript_uuid',
        'project': 'project_uuid',
    },
    Image: {
        'manuscript': 'manuscript_uuid',
    },
    Clla: {
        'manuscript': 'manuscript_uuid',
        'dating': 'dating_uuid',
    },
    Layouts: {
        'manuscript': 'manuscript_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    Codicology: {
        'manuscript': 'manuscript_uuid',
        'parchment_colour': 'parchment_colour_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    Quires: {
        'manuscript': 'manuscript_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    Watermarks: {
        'data_contributor': 'data_contributor_uuid',
    },
    ManuscriptMusicNotations: {
        'manuscript': 'manuscript_uuid',
        'music_notation_name': 'music_notation_name_uuid',
        'dating': 'dating_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    Origins: {
        'manuscript': 'manuscript_uuid',
        'origins_date': 'origins_date_uuid',
        'origins_place': 'origins_place_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    Provenance: {
        'manuscript': 'manuscript_uuid',
        'date_from': 'date_from_uuid',
        'date_to': 'date_to_uuid',
        'place': 'place_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    ManuscriptBindingMaterials: {
        'manuscript': 'manuscript_uuid',
        'material': 'material_uuid',
    },
    ManuscriptBindingDecorations: {
        'manuscript': 'manuscript_uuid',
        'decoration': 'decoration_uuid',
    },
    ManuscriptBindingComponents: {
        'manuscript': 'manuscript_uuid',
        'component': 'component_uuid',
    },
    Binding: {
        'manuscript': 'manuscript_uuid',
        'date': 'date_uuid',
        'place_of_origin': 'place_of_origin_uuid',
        'type_of_binding': 'type_of_binding_uuid',
        'style_of_binding': 'style_of_binding_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    Hands: {
        'dating': 'dating_uuid',
    },
    ManuscriptHands: {
        'manuscript': 'manuscript_uuid',
        'hand': 'hand_uuid',
        'script_name': 'script_name_uuid',
        'dating': 'dating_uuid',
        'data_contributor': 'data_contributor_uuid',
    },
    ManuscriptWatermarks: {
        'manuscript': 'manuscript_uuid',
        'watermark': 'watermark_uuid',
    },
    Traditions: {
        'genre': 'genre_uuid',
    },
    RiteNames: {
        'section': 'section_uuid',
        'ceremony': 'ceremony_uuid',
    },
    MassHour: {
        'type': 'type_uuid',
    },
    ChantDifferentia: {
        'chant_mode': 'chant_mode_uuid',
    },
    Topic: {
        'section': 'section_uuid',
        'parent': 'parent_uuid',
    },
    ContentTopic: {
        'content': 'content_uuid',
        'topic': 'topic_uuid',
    },
    TextStandarization: {
        'formula': 'formula_uuid',
    },
}

def _build_uuid_relation_alias(target_name):
    def getter(self):
        return getattr(self, target_name)

    def setter(self, value):
        setattr(self, target_name, value)

    return property(getter, setter)


def _install_uuid_relation_compat_aliases():
    for model_class, aliases in UUID_RELATION_COMPAT_ALIASES.items():
        for alias_name, target_name in aliases.items():
            if alias_name not in model_class.__dict__:
                setattr(model_class, alias_name, _build_uuid_relation_alias(target_name))

            alias_attname = f'{alias_name}_id'
            target_attname = f'{target_name}_id'
            if alias_attname not in model_class.__dict__:
                setattr(model_class, alias_attname, _build_uuid_relation_alias(target_attname))


_install_uuid_relation_compat_aliases()


class DeletedRecord(models.Model):
    model_label = models.CharField(max_length=128)
    category = models.CharField(max_length=16)
    object_uuid = models.UUIDField(db_index=True)
    source_pk = models.CharField(max_length=64, blank=True, null=True)
    deleted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'etl_deleted_records'
        verbose_name = 'ETL Deleted Record'
        verbose_name_plural = 'ETL Deleted Records'
        constraints = [
            models.UniqueConstraint(fields=['model_label', 'object_uuid'], name='etl_deleted_records_model_uuid_uniq'),
        ]
    

class AIQuery(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    project_id = models.IntegerField(default=0)
    question = models.TextField()
    status = models.CharField(max_length=20, default='pending')  # pending, running, completed, error
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    conversation = models.TextField(default='')  # JSON string of list of {"role": , "content": }
    result = models.TextField(default='')  # JSON string of list of {"query": , "result": {"columns": , "rows": }, "comment": }
    error = models.TextField(default='')
    execution_time = models.FloatField(default=0.0)
