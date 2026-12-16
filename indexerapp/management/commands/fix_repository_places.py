"""Give each manuscript the repository place of the city its name says.

eCLLA's legacy data had one place row per *repository name*, so every "Biblioteca
Capitolare" (Vercelli, Verona, ...) pointed to the Verona row, every "Bibliothèque
Municipale" to Colmar, every "Universitätsbibliothek" to Leipzig, and so on. The
repository and repository-city filters then return the wrong manuscripts.

The manuscript names follow "City, Repository, Shelfmark". For each manuscript whose
place has the same repository but another city, the command finds (or creates) the
place "City + Repository" and points the manuscript to it. Manuscripts whose name does
not follow the pattern, or whose repository differs too, are only listed.

Usually the right place already exists and only the manuscript (an ``ms`` row) changes.
Places is a ``main`` table (curated in eCatalogus): if a place has to be *created*,
``--apply`` is refused on a non-master instance unless ``--allow-local-places`` is given
(eCLLA's places exist only on eCLLA, so that is safe there).

    python manage.py fix_repository_places                 # plan only
    python manage.py fix_repository_places --apply
"""

from collections import Counter, defaultdict

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from etlapp.main_guard import main_writes_allowed
from indexerapp.models import Manuscripts, Places


def _norm(value):
    return ' '.join(str(value or '').split()).casefold()


def plan_repository_fixes():
    """(fixes, skipped): fixes are dicts with the manuscript, old place and target city/repository."""
    fixes, skipped = [], []
    queryset = Manuscripts.objects.exclude(contemporary_repository_place_uuid__isnull=True).select_related(
        'contemporary_repository_place_uuid')
    for ms in queryset:
        place = ms.contemporary_repository_place_uuid
        parts = [p.strip() for p in (ms.name or '').split(',')]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            continue
        name_city, name_repo = parts[0], parts[1]
        place_city = place.city_today_local_language or ''
        place_repo = place.repository_today_local_language or ''
        if _norm(name_city) == _norm(place_city):
            continue
        reason = None
        if name_city.isdigit():
            reason = 'the name does not start with a city'
        elif _norm(name_repo) != _norm(place_repo):
            reason = 'the repository in the name differs from the place as well'
        elif _norm(name_city) in _norm(place_city) or _norm(place_city) in _norm(name_city):
            reason = 'probably the same city written differently'
        entry = {'ms': ms, 'place': place, 'city': name_city, 'repository': place_repo or name_repo}
        if reason:
            entry['reason'] = reason
            skipped.append(entry)
        else:
            fixes.append(entry)
    return fixes, skipped


def _find_place(city, repository):
    candidates = list(Places.objects.filter(
        city_today_local_language__iexact=city, repository_today_local_language__iexact=repository))
    if not candidates:
        return None
    # the place most manuscripts already use
    usage = Counter(Manuscripts.objects.filter(contemporary_repository_place_uuid__in=[p.uuid for p in candidates])
                    .values_list('contemporary_repository_place_uuid', flat=True))
    return max(candidates, key=lambda p: (usage.get(p.uuid, 0), -p.pk))


class Command(BaseCommand):
    help = 'Points manuscripts to the repository place of the city in their name (eCLLA legacy data fix).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes. Without it only the plan is shown.')
        parser.add_argument('--allow-local-places', action='store_true',
                            help='Allow creating Places rows on an instance that is not the main master.')
        parser.add_argument('--verbose-list', action='store_true', help='List every manuscript, not only a summary.')

    def handle(self, *args, **options):
        fixes, skipped = plan_repository_fixes()

        by_target = defaultdict(list)
        for fix in fixes:
            by_target[(fix['city'], fix['repository'])].append(fix)

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{len(fixes)} manuscript(s) to move to {len(by_target)} place(s); {len(skipped)} left as they are'))
        for (city, repository), items in sorted(by_target.items()):
            existing = _find_place(city, repository)
            olds = Counter(f"{f['place'].city_today_local_language}" for f in items)
            self.stdout.write(f"  {city} | {repository}: {len(items)} ms "
                              f"({'existing place #' + str(existing.pk) if existing else 'new place'}; "
                              f"now: {', '.join(f'{k} x{v}' for k, v in olds.items())})")
            if options['verbose_list']:
                for f in items:
                    self.stdout.write(f"      {f['ms'].uuid}  {f['ms'].name}")
        if skipped:
            self.stdout.write(self.style.MIGRATE_HEADING('Not changed (check by hand):'))
            for s in skipped:
                self.stdout.write(f"  {s['ms'].name}  ->  place: {s['place'].city_today_local_language} | "
                                  f"{s['place'].repository_today_local_language}  ({s['reason']})")

        if not options['apply']:
            self.stdout.write(self.style.WARNING('Plan only. Run with --apply to write.'))
            return

        missing = [key for key in by_target if _find_place(*key) is None]
        if missing and not main_writes_allowed() and not options['allow_local_places']:
            raise CommandError(f'{len(missing)} place(s) must be created, and Places is a main table curated in '
                               'eCatalogus. On this instance pass --allow-local-places to create them locally.')

        created = moved = 0
        now = timezone.now()
        with transaction.atomic():
            for (city, repository), items in sorted(by_target.items()):
                target = _find_place(city, repository)
                if target is None:
                    template = items[0]['place']
                    target = Places.objects.create(
                        place_type=template.place_type,
                        city_today_local_language=city,
                        repository_today_local_language=repository,
                    )
                    created += 1
                moved += Manuscripts.objects.filter(pk__in=[f['ms'].pk for f in items]).update(
                    contemporary_repository_place_uuid=target, entry_date=now)
        self.stdout.write(self.style.SUCCESS(f'Done: {created} place(s) created, {moved} manuscript(s) moved.'))
