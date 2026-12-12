from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.question_bank import richtext, services as qs
from apps.question_bank.models import Question, QuestionType, Status
from apps.institutions.models import Role

from .base import ITGTestCase


class RichTextTests(ITGTestCase):
    def test_script_and_handlers_are_stripped(self):
        doc = richtext.from_html('<p onclick="x()">Hi <script>alert(1)</script><strong>there</strong></p><iframe src="//e"></iframe>'
                                 '<img src="javascript:alert(1)" onerror="a()">')
        html = richtext.to_html(doc)
        self.assertNotIn("script", html.lower())
        self.assertNotIn("onclick", html)
        self.assertNotIn("iframe", html)
        self.assertNotIn("javascript", html)
        self.assertIn("<strong>there</strong>", html)

    def test_text_is_escaped(self):
        doc = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "<b>x</b> & y"}]}]}
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp; y", richtext.to_html(doc))

    def test_lists_tables_headings_marks_roundtrip(self):
        html = ('<h2>T</h2><ul><li>a</li><li><em>b</em></li></ul><ol><li>c</li></ol>'
                '<table><tr><th>h</th></tr><tr><td><u>d</u></td></tr></table><blockquote>q</blockquote>')
        out = richtext.to_html(richtext.from_html(html))
        for frag in ("<h2>", "<ul>", "<ol>", "<table>", "<th>", "<u>d</u>", "<em>b</em>", "<blockquote>"):
            self.assertIn(frag, out)

    def test_sanitize_hostile_json(self):
        bad = {"type": "doc", "content": [{"type": "script", "content": []}, {"type": "paragraph", "content": [
            {"type": "text", "text": "ok", "marks": [{"type": "link", "attrs": {"href": "javascript:1"}}]}]}]}
        clean = richtext.sanitize_doc(bad)
        self.assertEqual(richtext.plain_text(clean), "ok")
        self.assertNotIn("link", str(clean))


class QuestionLifecycleTests(ITGTestCase):
    def mcq_post(self, **over):
        data = {"curriculum_subject": self.cs.pk, "chapter": self.chapters[2].pk, "topic": "", "qtype": QuestionType.objects.get(code="mcq").pk,
                "difficulty": "EASY", "cognitive_level": "REMEMBER", "marks": "1", "language": "EN", "code": "", "provenance": "ORIGINAL",
                "rights_status": "ORIGINAL", "source_title": "Teacher notes", "source_note": "p.4",
                "content_html": "<p>Pick the <strong>verb</strong>: run, table, blue, soft.</p><script>alert(1)</script>",
                "option_html": ["<p>run</p>", "<p>table</p>", "<p>blue</p>", "<p>soft</p>"], "option_correct": "0"}
        data.update(over)
        return data

    def test_create_mcq_through_view(self):
        c = self.client_for(self.teacher)
        r = c.post(reverse("question_bank:create"), self.mcq_post())
        self.assertEqual(r.status_code, 302, r.content.decode()[:500] if r.status_code == 200 else "")
        q = Question.objects.get(bank__institution=self.inst, source__title="Teacher notes")
        self.assertEqual(q.status, Status.DRAFT)
        self.assertEqual(q.current_version.number, 1)
        opts = list(q.current_version.options.all())
        self.assertEqual([o.is_correct for o in opts], [True, False, False, False])
        self.assertNotIn("script", str(q.current_version.content))
        self.assertTrue(q.code.startswith("Q"))

    def test_mcq_without_single_correct_option_rejected(self):
        c = self.client_for(self.teacher)
        before = Question.objects.count()
        r = c.post(reverse("question_bank:create"), self.mcq_post(option_correct=""))
        self.assertEqual(r.status_code, 200)
        self.assertIn("Exactly one correct option", r.content.decode())
        self.assertEqual(Question.objects.count(), before)

    def test_missing_expected_answer_rejected(self):
        with self.assertRaises(ValidationError) as cm:
            self.make_question(qtype="short", answer="", publish=False)
        self.assertIn("Expected answer is missing", " ".join(cm.exception.messages))

    def test_subquestion_marks_must_sum(self):
        t = QuestionType.objects.get(code="comprehension")
        payload = {"content": richtext.from_plain("Read."), "marks": 10, "answer": None, "options": [], "rubric": [], "parts": [
            {"content": richtext.from_plain("a?"), "marks": 3, "answer": richtext.from_plain("x")},
            {"content": richtext.from_plain("b?"), "marks": 3, "answer": richtext.from_plain("y")}]}
        with self.assertRaises(ValidationError) as cm:
            qs.create_question(user=self.owner, institution=self.inst, qtype=t, payload=payload, chapter=self.chapters[1])
        self.assertIn("must equal the question marks", " ".join(cm.exception.messages))

    def test_edit_creates_version_and_returns_published_question_to_draft(self):
        q = self.make_question(text="Original wording of the question?")
        v1 = q.current_version
        c = self.client_for(self.teacher)
        r = c.post(reverse("question_bank:edit", args=[q.pk]), {
            "curriculum_subject": self.cs.pk, "chapter": self.chapters[1].pk, "qtype": q.qtype.pk, "difficulty": "HARD", "cognitive_level": "APPLY",
            "marks": "3", "language": "EN", "code": q.code, "provenance": "ORIGINAL", "rights_status": "ORIGINAL",
            "content_html": "<p>Edited wording of the question?</p>", "answer_html": "<p>Edited answer</p>", "change_note": "typo"})
        self.assertEqual(r.status_code, 302)
        q.refresh_from_db()
        self.assertEqual(q.current_version.number, 2)
        self.assertEqual(q.status, Status.DRAFT)
        self.assertEqual(q.difficulty, "HARD")
        v1.refresh_from_db()
        self.assertIn("Original wording", richtext.plain_text(v1.content))  # history is immutable
        self.assertFalse(Question.objects.generator_pool(self.inst).filter(pk=q.pk).exists())

    def test_workflow_reject_requires_reason_and_publish_requires_approval(self):
        q = self.make_question(publish=False)
        with self.assertRaises(ValidationError):
            qs.transition(user=self.reviewer, role=Role.REVIEWER, institution=self.inst, question=q, to_status=Status.REJECTED)
        qs.transition(user=self.reviewer, role=Role.REVIEWER, institution=self.inst, question=q, to_status=Status.REJECTED, comment="Wrong answer key")
        q.refresh_from_db()
        self.assertEqual(q.status, Status.REJECTED)
        self.assertEqual(q.reviews.first().comment, "Wrong answer key")
        with self.assertRaises(ValidationError):  # cannot jump straight to published
            qs.transition(user=self.reviewer, role=Role.REVIEWER, institution=self.inst, question=q, to_status=Status.PUBLISHED)

    def test_only_approved_and_published_reach_generator(self):
        eligible = set(Question.objects.generator_pool(self.inst).values_list("status", flat=True))
        self.assertEqual(eligible, {Status.PUBLISHED})
        d = self.make_question(publish=False, text="Draft only question text one?")
        a = self.make_question(text="Approved question text two?")
        Question.objects.filter(pk=a.pk).update(status=Status.APPROVED)
        pool = set(Question.objects.generator_pool(self.inst).values_list("pk", flat=True))
        self.assertIn(a.pk, pool)
        self.assertNotIn(d.pk, pool)

    def test_duplicate_detection_exact_and_near(self):
        q = self.make_question(text="Explain the difference between weather and climate in detail.")
        st = qs.search_text_for(richtext.from_plain("Explain the difference between weather and climate in detail."))
        self.assertIn(q.pk, [d.pk for d in qs.find_duplicates(self.inst, self.cs, q.qtype, st)])
        near = qs.search_text_for(richtext.from_plain("Explain the difference between weather and climate in details."))
        self.assertIn(q.pk, [d.pk for d in qs.find_duplicates(self.inst, self.cs, q.qtype, near)])
        other = qs.search_text_for(richtext.from_plain("Describe your favourite hobby."))
        self.assertEqual(qs.find_duplicates(self.inst, self.cs, q.qtype, other), [])

    def test_duplicates_not_found_across_other_institutions(self):
        q = self.make_question(text="Unique private wording zebra quartz?")
        st = qs.search_text_for(richtext.from_plain("Unique private wording zebra quartz?"))
        self.assertEqual(qs.find_duplicates(self.other, self.cs, q.qtype, st), [])

    def test_unique_code_per_bank(self):
        self.make_question(code="CODE-1", text="First question about nouns?")
        with self.assertRaises(ValidationError):
            self.make_question(code="CODE-1", text="Second question about verbs?")

    def test_disabled_subject_not_allowed(self):
        from apps.academics.models import Subject
        Subject.objects.filter(code="english").update(is_enabled=False)
        with self.assertRaises(ValidationError):
            self.make_question(text="Subject disabled question?")

    def test_passage_stored_once_for_multiple_questions(self):
        from apps.question_bank.models import Passage
        ps = Passage.objects.filter(bank__institution=self.inst)
        self.assertEqual(ps.count(), 3)
        q = Question.objects.filter(passage__isnull=False).first()
        self.assertNotIn(richtext.plain_text(q.passage.content)[:30], richtext.plain_text(q.current_version.content))
