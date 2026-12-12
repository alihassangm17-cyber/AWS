from django.core.management.base import BaseCommand

from apps.question_bank.seeding import DEMO_PASSWORD, seed_demo


class Command(BaseCommand):
    help = "Load DEMO CONTENT (fake board, Class 9 English, ~50 clearly labelled demo questions, demo users). Development only."

    def add_arguments(self, parser):
        parser.add_argument("--password", default=DEMO_PASSWORD, help="Password for the demo users")

    def handle(self, *args, **opts):
        r = seed_demo(opts["password"])
        self.stdout.write(self.style.SUCCESS(
            f"Demo ready: {r['created']} new questions, {r['shared']} shared. Sign in as owner@demo.test / teacher@demo.test / "
            f"reviewer@demo.test / platform@demo.test with password '{r['password']}'. DEMO CONTENT is not an official question bank."))
