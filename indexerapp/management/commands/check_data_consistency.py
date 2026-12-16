"""Report names written in several ways (letter case, spaces, 1-3 typos). Read-only.

The same check as the "Data consistency" tool (/static/page.html?p=data_consistency),
which is also where the groups can be repaired.

    python manage.py check_data_consistency                      # every preset, case/space only
    python manage.py check_data_consistency --distance 2         # also up to 2 typos
    python manage.py check_data_consistency --model Clla --field liturgical_genre
"""

import json

from django.core.management.base import BaseCommand, CommandError

from indexerapp import data_consistency as dc


class Command(BaseCommand):
    help = 'Lists groups of values that look like one name written differently. Writes nothing.'

    def add_arguments(self, parser):
        parser.add_argument('--model', help='Table (model name), e.g. Clla. Default: every preset.')
        parser.add_argument('--field', action='append', dest='fields', help='Column; repeat for several.')
        parser.add_argument('--mode', choices=['values', 'records'], default=None)
        parser.add_argument('--distance', type=int, default=0, help=f'Allowed typos, 0-{dc.MAX_DISTANCE} (default 0).')
        parser.add_argument('--accents', action='store_true', help='Ignore accents.')
        parser.add_argument('--punctuation', action='store_true', help='Ignore punctuation.')
        parser.add_argument('--min-length', type=int, default=4, help='Shorter values are compared for case only.')
        parser.add_argument('--json', action='store_true')

    def handle(self, *args, **options):
        if options['model']:
            if not options['fields']:
                raise CommandError('--model needs at least one --field')
            checks = [{'model': options['model'], 'fields': options['fields'],
                       'mode': options['mode'] or 'values', 'label': options['model']}]
        else:
            checks = dc.PRESETS

        results = []
        for check in checks:
            try:
                result = dc.find_groups(
                    check['model'], check['fields'], mode=options['mode'] or check['mode'],
                    max_distance=options['distance'], ignore_accents=options['accents'],
                    ignore_punctuation=options['punctuation'], min_length=options['min_length'],
                )
            except dc.ConsistencyError as exc:
                raise CommandError(f"{check['label']}: {exc}") from exc
            result['label'] = check['label']
            results.append(result)

        if options['json']:
            self.stdout.write(json.dumps(results, ensure_ascii=False, indent=2, default=str))
            return

        for result in results:
            self.stdout.write(self.style.MIGRATE_HEADING(
                f"{result['label']} ({result['table']}.{'+'.join(result['fields'])}): "
                f"{result['group_count']} group(s) in {result['distinct_values']} distinct values"
            ))
            for group in result['groups']:
                parts = [f"{v['value']!r} x{v['rows']}" + (f" (d={v['distance']})" if v['distance'] else '')
                         for v in group['variants']]
                self.stdout.write('  - ' + ' | '.join(parts))
