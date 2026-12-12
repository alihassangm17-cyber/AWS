"""Reference data and DEMO content seeding (data lives in fixtures/demo_english.json)."""
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.academics.models import Chapter, Curriculum, CurriculumSubject, EducationBoard, GradeLevel, Subject, Topic
from apps.branding.services import ensure_default_profiles
from apps.institutions.models import Institution, InstitutionMembership, Role

from . import richtext, services
from .models import Passage, Question, QuestionType, Status

FIXTURE = Path(__file__).parent / "fixtures" / "demo_english.json"
DEMO_PASSWORD = "demo-pass-12345"


def seed_reference_data():
    """Question types and subjects. English is the only enabled subject in V1."""
    services.ensure_question_types()
    Subject.objects.update_or_create(code="english", defaults={"name": "English", "is_enabled": True})
    for code, name in [("mathematics", "Mathematics"), ("physics", "Physics"), ("chemistry", "Chemistry"),
                       ("biology", "Biology"), ("computer-science", "Computer Science")]:
        Subject.objects.get_or_create(code=code, defaults={"name": name, "is_enabled": False})


def seed_demo_academics():
    """A clearly fake DEMO board/curriculum (no real board scheme is invented)."""
    seed_reference_data()
    data = json.loads(FIXTURE.read_text())
    board, _ = EducationBoard.objects.get_or_create(code="demo", defaults={"name": "DEMO Board (not a real board)"})
    cur, _ = Curriculum.objects.get_or_create(board=board, name="DEMO Curriculum", version="2026")
    grade, _ = GradeLevel.objects.get_or_create(curriculum=cur, level=9, defaults={"name": "Class 9"})
    off, _ = CurriculumSubject.objects.get_or_create(grade=grade, subject=Subject.objects.get(code="english"))
    chapters = {}
    for ch in data["chapters"]:
        c, _ = Chapter.objects.get_or_create(curriculum_subject=off, number=ch["number"], defaults={"title": ch["title"]})
        chapters[ch["number"]] = c
        for i, t in enumerate(ch["topics"]):
            Topic.objects.get_or_create(chapter=c, name=t, defaults={"order": i})
    return off, chapters, data


@transaction.atomic
def seed_demo(password=DEMO_PASSWORD):
    off, chapters, data = seed_demo_academics()
    User = get_user_model()
    inst, _ = Institution.objects.get_or_create(slug="demo-academy", defaults={
        "name": "Demo Academy", "tagline": "DEMO CONTENT", "address": "1 Demo Road, Lahore", "phone": "042-0000000",
        "email": "info@demo.test", "website": "https://demo.test"})
    users = {}
    for key, role in (("owner", Role.OWNER), ("teacher", Role.TEACHER), ("reviewer", Role.REVIEWER)):
        u = User.objects.filter(email=f"{key}@demo.test").first() or User.objects.create_user(f"{key}@demo.test", password, full_name=f"Demo {key.title()}")
        InstitutionMembership.objects.get_or_create(user=u, institution=inst, defaults={"role": role})
        users[key] = u
    platform = User.objects.filter(email="platform@demo.test").first() or User.objects.create_user(
        "platform@demo.test", password, full_name="Demo Platform Admin", is_platform_admin=True)
    ensure_default_profiles(inst)
    bank = services.private_bank(inst)
    passages = {}
    for key, p in data["passages"].items():
        title = f"[DEMO] {p['title']}"
        passages[key] = Passage.objects.filter(bank=bank, title=title).first() or Passage.objects.create(
            bank=bank, title=title, content=richtext.from_plain(p["text"]), curriculum_subject=off, chapter=chapters[1], created_by=users["owner"])
    created = 0
    types = {t.code: t for t in QuestionType.objects.all()}
    for q in data["questions"]:
        if Question.objects.filter(bank=bank, code=q["code"]).exists():
            continue
        qt = types[q["type"]]
        payload = {"content": richtext.from_plain(q["content"]), "marks": q["marks"],
                   "answer": richtext.from_plain(q["answer"]) if q.get("answer") else None,
                   "explanation": richtext.from_plain(q["explanation"]) if q.get("explanation") else None,
                   "options": [{"content": richtext.from_plain(o), "is_correct": i == q["correct"]} for i, o in enumerate(q.get("options", []))],
                   "parts": [{"label": chr(97 + i), "content": richtext.from_plain(p["text"]), "marks": p["marks"],
                              "answer": richtext.from_plain(p["answer"])} for i, p in enumerate(q.get("parts", []))], "rubric": []}
        ch = chapters[q["chapter"]]
        topic = Topic.objects.filter(chapter=ch, name=q.get("topic")).first()
        obj = services.create_question(
            user=users["owner"], institution=inst, qtype=qt, payload=payload, chapter=ch, topic=topic, difficulty=q["difficulty"],
            code=q["code"], bank=bank, passage=passages.get(q.get("passage")), source=None, source_note="DEMO CONTENT")
        for to in (Status.APPROVED, Status.PUBLISHED):
            services.transition(user=users["owner"], role=Role.OWNER, institution=inst, question=obj, to_status=to, comment="demo seed")
        created += 1
    # a few platform-shared demo questions, visible to every institution
    sb = services.shared_bank()
    shared = 0
    for q in [x for x in data["questions"] if x["type"] == "mcq"][:3]:
        code = q["code"].replace("DEMO-MCQ", "DEMO-SHARED")
        if Question.objects.filter(bank=sb, code=code).exists():
            continue
        payload = {"content": richtext.from_plain(q["content"]), "marks": 1, "options": [
            {"content": richtext.from_plain(o), "is_correct": i == q["correct"]} for i, o in enumerate(q["options"])]}
        obj = services.create_question(user=platform, institution=inst, qtype=types["mcq"], payload=payload, chapter=chapters[q["chapter"]],
                                       code=code, bank=sb, difficulty=q["difficulty"], source_note="DEMO CONTENT (shared)")
        for to in (Status.APPROVED, Status.PUBLISHED):
            services.transition(user=platform, role=None, institution=inst, question=obj, to_status=to, comment="demo seed")
        shared += 1
    return {"institution": inst, "created": created, "shared": shared, "password": password}
