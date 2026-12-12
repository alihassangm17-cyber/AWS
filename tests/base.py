import copy
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from apps.academics.models import Chapter, CurriculumSubject
from apps.institutions.models import Institution, InstitutionMembership, Role
from apps.question_bank import richtext, services as qs
from apps.question_bank.models import QuestionType, Status
from apps.question_bank.seeding import DEMO_PASSWORD, seed_demo

import logging
logging.getLogger("django.request").setLevel(logging.CRITICAL)
_TMP = tempfile.mkdtemp(prefix="itg-test-media-")
User = get_user_model()

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")

BLUEPRINT = {
    "name": "Class 9 English 50", "exam_title": "First Term Examination", "topics": [], "total_marks": "50", "duration_minutes": 90,
    "language": "EN", "instructions": "Read carefully.", "difficulty": {"EASY": 30, "MEDIUM": 50, "HARD": 20}, "difficulty_hard": False,
    "difficulty_tolerance": 15, "reuse_policy": "ALLOW", "reuse_window_days": 90, "chapter_weights": [],
    "sections": [
        {"title": "Section A: MCQs", "instructions": "Choose the correct option.", "qtypes": ["mcq"], "marks_per_question": "1", "displayed": 10, "attempt": 10},
        {"title": "Section B: Short Questions", "instructions": "", "qtypes": ["short"], "marks_per_question": "3", "displayed": 8, "attempt": 5},
        {"title": "Section C: Long Questions", "instructions": "", "qtypes": ["essay", "comprehension", "letter", "application"],
         "marks_per_question": "10", "displayed": 4, "attempt": 2},
        {"title": "Section D: Grammar", "instructions": "", "qtypes": ["grammar", "fill_blank", "tenses", "active_passive", "direct_indirect",
                                                                    "sentence_correction", "parts_of_speech"],
         "marks_per_question": "1", "displayed": 5, "attempt": 5}],
}


@override_settings(MEDIA_ROOT=_TMP, GENERATOR_TIME_LIMIT_SECONDS=5)
class ITGTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        r = seed_demo()
        cls.inst = r["institution"]
        cls.owner = User.objects.get(email="owner@demo.test")
        cls.teacher = User.objects.get(email="teacher@demo.test")
        cls.reviewer = User.objects.get(email="reviewer@demo.test")
        cls.platform = User.objects.get(email="platform@demo.test")
        cls.cs = CurriculumSubject.objects.get()
        cls.chapters = {c.number: c for c in Chapter.objects.filter(curriculum_subject=cls.cs)}
        cls.other, cls.other_owner = cls.make_institution("Other Academy", "owner@other.test")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()

    @staticmethod
    def make_institution(name, email):
        inst = Institution.objects.create(name=name, slug=name.lower().replace(" ", "-"))
        u = User.objects.create_user(email, DEMO_PASSWORD)
        InstitutionMembership.objects.create(user=u, institution=inst, role=Role.OWNER)
        return inst, u

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        return c

    def blueprint(self, **over):
        bp = copy.deepcopy(BLUEPRINT)
        bp["curriculum_subject"] = str(self.cs.pk)
        bp["chapters"] = [str(c.pk) for c in self.chapters.values()]
        bp.update(over)
        return bp

    def generate(self, user=None, seed=11, **over):
        from apps.generator import services as gs
        return gs.generate_paper(institution=self.inst, user=user or self.teacher, bp=self.blueprint(**over), seed=seed)

    def make_question(self, institution=None, user=None, qtype="short", marks=3, text="A test question about grammar rules?",
                      answer="An answer.", chapter=1, difficulty="MEDIUM", publish=True, code=None, options=None):
        institution = institution or self.inst
        user = user or self.owner
        t = QuestionType.objects.get(code=qtype)
        payload = {"content": richtext.from_plain(text), "marks": marks, "answer": richtext.from_plain(answer) if answer else None,
                   "options": options or [], "parts": [], "rubric": []}
        q = qs.create_question(user=user, institution=institution, qtype=t, payload=payload, chapter=self.chapters[chapter],
                               difficulty=difficulty, code=code)
        if publish:
            for to in (Status.APPROVED, Status.PUBLISHED):
                qs.transition(user=user, role=Role.OWNER, institution=institution, question=q, to_status=to)
        return q
