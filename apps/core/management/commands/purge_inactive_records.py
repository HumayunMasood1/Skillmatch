from django.core.management.base import BaseCommand
from apps.audit.tasks import run_retention_purge


class Command(BaseCommand):
    help = 'Enforce 12-month inactive-record retention policy and scheduled deletions.'

    def add_arguments(self, parser):
        parser.add_argument('--months', type=int, default=None, help='Override retention threshold in months')

    def handle(self, *args, **options):
        result = run_retention_purge(months=options.get('months'))
        self.stdout.write(
            self.style.SUCCESS(
                f"Retention policy complete: {result['anonymized_profiles']} profile(s) anonymized, "
                f"{result['deactivated_users']} user(s) deactivated."
            )
        )
