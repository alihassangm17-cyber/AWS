"""The 26-step definition-of-done workflow, driven only through HTTP views."""
import csv
import io
import json
import unittest

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.institutions.models import Institution
from apps.papers.models import GeneratedPaper
from apps.question_bank import richtext
from apps.question_bank.models import Question
from apps.question_bank.seeding import seed_demo_academics
from apps.imports.validators import REQUIRED_HEADERS as HDR

from .base import _TMP, PNG
from .test_branding_pdf import HAVE_CHROMIUM, PdfReader, pdf_text

User = get_user_model()
PW = "a-long-strong-pass-9"


@override_settings(MEDIA_ROOT=_TMP, GENERATOR_TIME_LIMIT_SECONDS=5)
class DefinitionOfDoneWorkflow(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.question_bank.services import ensure_question_types
        ensure_question_types()
        cls.off, cls.chapters, _ = seed_demo_academics()

    def rows(self):
        out = []
        for i in range(14):
            out.append({"question_code": f"M{i}", "class": "Class 9", "subject": "English", "chapter": "2", "topic": "Tenses", "question_type": "mcq",
                        "question_content": f"Choose the correct word number {i}: alpha{i}, beta{i}, gamma{i}.", "difficulty": ["EASY", "MEDIUM", "HARD"][i % 3],
                        "marks": "1", "language": "EN", "rights_status": "ORIGINAL", "option_a": f"alpha{i}", "option_b": f"beta{i}",
                        "option_c": f"gamma{i}", "option_d": f"delta{i}", "correct_option": "abcd"[i % 4]})
        for i in range(6):
            out.append({"question_code": f"S{i}", "class": "Class 9", "subject": "English", "chapter": "1", "topic": "Comprehension", "question_type": "short",
                        "question_content": f"Explain short topic number {i} using your own words.", "difficulty": "MEDIUM", "marks": "3",
                        "answer": f"Model answer {i}", "language": "EN", "rights_status": "ORIGINAL"})
        return out

    def test_end_to_end(self):
        # 1-2 administrator registers and configures name and logo
        admin = Client()
        r = admin.post(reverse("accounts:register"), {"institution_name": "Bright Academy", "full_name": "Admin A", "email": "admin@bright.test",
                                                      "password": PW, "password_confirm": PW})
        self.assertEqual(r.status_code, 302)
        inst = Institution.objects.get(name="Bright Academy")
        r = admin.post(reverse("institutions:settings"), {"name": "Bright Academy", "tagline": "Think", "address": "Main Rd", "phone": "1", "email": "i@bright.test",
                                                          "website": "", "header_text": "", "footer_text": "", "logo": SimpleUploadedFile("logo.png", PNG, "image/png")})
        self.assertEqual(r.status_code, 302)
        # users: teacher and reviewer
        for email, role in (("teacher@bright.test", "TEACHER"), ("rev@bright.test", "REVIEWER")):
            admin.post(reverse("institutions:users"), {"email": email, "full_name": email, "role": role, "password": PW})
        # 3-5 teacher signs in and imports questions
        teacher = Client()
        self.assertTrue(teacher.login(username="teacher@bright.test", password=PW))
        self.assertEqual(teacher.get(reverse("question_bank:list")).status_code, 200)
        rows = self.rows()
        headers = HDR
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=headers, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        r = teacher.post(reverse("imports:list"), {"file": SimpleUploadedFile("bank.csv", buf.getvalue().encode()), "curriculum_subject": str(self.off.pk),
                                                   "rights_status": "ORIGINAL"})
        batch_url = r["Location"]
        batch_id = batch_url.strip("/").split("/")[-1]
        teacher.post(reverse("imports:validate", args=[batch_id]))
        r = teacher.post(reverse("imports:commit", args=[batch_id]), {"selection_submitted": "1", "include": [str(i) for i in range(2, 22)]})
        qs = Question.objects.filter(bank__institution=inst)
        self.assertEqual(qs.count(), 20)
        self.assertEqual(set(qs.values_list("status", flat=True)), {"DRAFT"})
        # a teacher creates one more question manually
        mcq = Question.objects.filter(bank__institution=inst, qtype__code="mcq").first().qtype
        r = teacher.post(reverse("question_bank:create"), {
            "curriculum_subject": self.off.pk, "chapter": self.chapters[2].pk, "qtype": mcq.pk, "difficulty": "EASY", "cognitive_level": "REMEMBER",
            "marks": "1", "language": "EN", "provenance": "ORIGINAL", "rights_status": "ORIGINAL",
            "content_html": "<p>Manually created: pick the verb.</p>", "option_html": ["<p>jump</p>", "<p>tree</p>"], "option_correct": "0"})
        self.assertEqual(r.status_code, 302)
        # 6 review and publish: teacher cannot, reviewer can
        ids = [str(i) for i in Question.objects.filter(bank__institution=inst).values_list("pk", flat=True)]
        teacher.post(reverse("question_bank:bulk"), {"to": "APPROVED", "ids": ids})
        self.assertEqual(Question.objects.filter(bank__institution=inst, status="APPROVED").count(), 0)
        reviewer = Client()
        reviewer.login(username="rev@bright.test", password=PW)
        reviewer.post(reverse("question_bank:bulk"), {"to": "APPROVED", "ids": ids})
        reviewer.post(reverse("question_bank:bulk"), {"to": "PUBLISHED", "ids": ids})
        self.assertEqual(Question.objects.filter(bank__institution=inst, status="PUBLISHED").count(), 21)
        # 7-9 wizard: blueprint, chapters, marks -> generated paper (15 marks)
        c = teacher
        c.get("/generator/?new=1")
        c.post("/generator/", {"step": 1, "action": "next", "curriculum_subject": str(self.off.pk), "exam_title": "Unit Test", "name": "Unit Test BP", "language": "EN"})
        c.post("/generator/", {"step": 2, "action": "next", "chapters": [str(self.chapters[1].pk), str(self.chapters[2].pk)]})
        c.post("/generator/", {"step": 3, "action": "next", "total_marks": "15", "duration_minutes": "30"})
        c.post("/generator/", {"step": 4, "action": "next", "reuse_policy": "ALLOW", "reuse_window_days": "30", "difficulty_tolerance": "15"})
        c.post("/generator/", {"step": 5, "action": "next", "sec_title_0": "Section A", "sec_qtypes_0": ["mcq"], "sec_marks_0": "1", "sec_disp_0": "6", "sec_att_0": "6",
                               "sec_title_1": "Section B", "sec_qtypes_1": ["short"], "sec_marks_1": "3", "sec_disp_1": "4", "sec_att_1": "3"})
        r = c.post("/generator/", {"step": 7, "action": "generate", "name": "Unit Test BP", "exam_title": "Unit Test", "save_blueprint": "on", "seed": "5"})
        self.assertEqual(r.status_code, 302, r.content.decode()[:600])
        paper = GeneratedPaper.objects.get(institution=inst)
        self.assertEqual(paper.validation_state, "VALID", paper.validation_report)
        # 10 editor opens
        self.assertContains(c.get(r["Location"]), "Paper settings")
        act = reverse("papers:action", args=[paper.pk])
        doc = json.loads(json.dumps(__import__("apps.papers.services", fromlist=["x"]).serialize(paper)))
        # 11 remove an unwanted question, 12 replace, 13 custom, 14 edit MCQ
        mcq_q = doc["sections"][0]["questions"][0]
        c.post(act, {"op": "remove", "uid": mcq_q["uid"]}, HTTP_HX_REQUEST="true")
        paper.refresh_from_db()
        self.assertEqual(paper.validation_state, "INVALID")
        unused = Question.objects.generator_pool(inst).filter(qtype__code="mcq").exclude(
            pk__in=[q["source_question_id"] for s in doc["sections"] for q in s["questions"]]).first()
        sec_a = doc["sections"][0]["id"]
        c.post(act, {"op": "add_bank", "section": sec_a, "question": str(unused.pk)}, HTTP_HX_REQUEST="true")
        paper.refresh_from_db()
        self.assertEqual(paper.validation_state, "VALID")
        sec_b = doc["sections"][1]
        short_q = sec_b["questions"][0]
        c.post(act, {"op": "remove", "uid": short_q["uid"]})
        c.post(act, {"op": "add_custom", "section": sec_b["id"], "qtype": "short", "marks": "3", "difficulty": "EASY", "chapter": str(self.chapters[1].pk),
                     "content_html": "<p>Custom: why is practice important?</p>", "answer_html": "<p>It builds skill.</p>", "save_to_bank": "on"})
        paper.refresh_from_db()
        self.assertEqual(paper.validation_state, "VALID", paper.validation_report)
        self.assertTrue(Question.objects.filter(bank__institution=inst, status="DRAFT", search_text__contains="why is practice important").exists())
        cur = __import__("apps.papers.services", fromlist=["x"]).serialize(paper)
        target = next(q for s in cur["sections"] for q in s["questions"] if q["snapshot"]["type_code"] == "mcq")
        c.post(act, {"op": "edit_question", "uid": target["uid"], "qtype": "mcq", "marks": "1", "content_html": "<p>Edited MCQ?</p>",
                     "option_html": ["<p>one</p>", "<p>two</p>", "<p>three</p>"], "option_correct": "2"})
        paper.refresh_from_db()
        cur = __import__("apps.papers.services", fromlist=["x"]).serialize(paper)
        edited = next(q for s in cur["sections"] for q in s["questions"] if q["uid"] == target["uid"])
        self.assertEqual([o["is_correct"] for o in edited["snapshot"]["options"]], [False, False, True])
        # 15 marks recalculated
        self.assertEqual(paper.validation_report["totals"]["attemptable_marks"], "15.00")
        # 16-19 design: name override, logo, watermark, header/footer, preview
        studio = reverse("branding:paper", args=[paper.pk])
        logo_id = c.post(reverse("branding:upload"), {"kind": "logo", "image": SimpleUploadedFile("l.png", PNG)}).json()["asset_id"]
        form = {"template": "BOARD", "institution_name_override": "Bright Academy (Girls Campus)", "logo_asset_id": logo_id, "logo_position": "BOTH",
                "show_institution_name": "on", "wm_type": "text", "wm_text": "PRACTICE PAPER", "wm_opacity": "0.1", "f_text": "Good luck", "f_page_number": "on",
                "header_text": "Mid-Term", "action": "save"}
        self.assertEqual(c.post(studio, form).status_code, 302)
        pv = c.post(studio, dict(form, action="preview")).content.decode()
        self.assertIn("Girls Campus", pv)
        # 20 finalize
        c.post(reverse("papers:finalize", args=[paper.pk]))
        paper.refresh_from_db()
        self.assertEqual(paper.status, "FINAL")
        frozen = __import__("apps.papers.services", fromlist=["x"]).serialize(paper)
        # 26 bank edits later do not change the finalized paper
        bq = Question.objects.get(pk=cur["sections"][1]["questions"][0]["source_question_id"] or Question.objects.filter(bank__institution=inst, qtype__code="short").first().pk) \
            if cur["sections"][1]["questions"][0]["source_question_id"] else Question.objects.filter(bank__institution=inst, qtype__code="short").first()
        c.post(reverse("question_bank:edit", args=[bq.pk]), {"curriculum_subject": self.off.pk, "chapter": bq.chapter_id, "qtype": bq.qtype_id, "difficulty": "HARD",
                                                              "cognitive_level": "APPLY", "marks": "3", "language": "EN", "code": bq.code, "provenance": "ORIGINAL",
                                                              "rights_status": "ORIGINAL", "content_html": "<p>REWRITTEN IN BANK</p>", "answer_html": "<p>z</p>"})
        self.assertEqual(__import__("apps.papers.services", fromlist=["x"]).serialize(paper), frozen)
        # 21-25 documents
        if HAVE_CHROMIUM and PdfReader:
            c.post(reverse("exports:generate", args=[paper.pk]), {"kind": "all"})
            self.assertEqual(paper.exports.count(), 4)
            by_kind = {e.kind: e for e in paper.exports.all()}
            r = c.get(reverse("exports:download", args=[by_kind["question_paper"].pk]))
            self.assertEqual(r.status_code, 200)
            pages, text = pdf_text(b"".join(r.streaming_content))
            self.assertIn("Girls Campus", text)
            self.assertIn("Total: 15 Marks", text)
            self.assertNotIn("REWRITTEN IN BANK", text)
            self.assertIn("Edited MCQ?", text)
            _, key = pdf_text(b"".join(c.get(reverse("exports:download", args=[by_kind["answer_key"].pk])).streaming_content))
            self.assertIn("ANSWER KEY", key)
            self.assertIn("(C)", key)               # the edited MCQ's new correct option
        # outsiders cannot download
        outsider = Client()
        outsider.post(reverse("accounts:register"), {"institution_name": "Evil School", "full_name": "E", "email": "e@evil.test", "password": PW, "password_confirm": PW})
        self.assertEqual(outsider.get(reverse("papers:editor", args=[paper.pk])).status_code, 404)
