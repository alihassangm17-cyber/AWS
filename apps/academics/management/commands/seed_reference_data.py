from django.core.management.base import BaseCommand

from apps.question_bank.seeding import seed_reference_data


class Command(BaseCommand):
    help = "Create question types and subjects (English enabled). Safe to re-run. Required once on every install."

    def handle(self, *args, **opts):
        seed_reference_data()
        self.stdout.write(self.style.SUCCESS("Reference data ready."))
