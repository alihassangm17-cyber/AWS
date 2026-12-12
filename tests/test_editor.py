import json
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from apps.papers import editor_services as es, marking, services as ps
from apps.papers.models import PaperEditEvent
from apps.question_bank import richtext
from apps.question_bank.models import Question, QuestionType
from apps.question_bank.forms import parse_rich_post

from .base import ITGTestCase


def doc(p):
    return ps.serialize(p)


def first_q(p, si=0, qi=0):
    return doc(p)["sections"][si]["questions"][qi]


class EditorTests(ITGTestCase):
    def setUp(self):
        self.paper = self.generate(seed=21)

    def refresh(self):
        self.paper.refresh_from_db()
        return self.paper

    def test_remove_recalculates_totals_numbering_and_revalidates(self):
        uid = first_q(self.paper)["uid"]
        before = marking.paper_totals(doc(self.paper))
        es.remove_question(self.paper, self.teacher, uid)
        p = self.refresh()
        after = marking.paper_totals(doc(p))
        self.assertEqual(after["question_count"], before["question_count"] - 1)
        self.assertEqual(after["attemptable_marks"], Decimal(49))
        self.assertEqual(after["sections"][0]["displayed_marks"], Decimal(9))
        self.assertEqual(p.validation_state, "INVALID")
        self.assertTrue(any("do not match the required total" in i["message"] for i in p.validation_report["issues"]))
        nums = [n for n, _, _ in marking.numbered(doc(p))]
        self.assertEqual(nums, list(range(1, after["question_count"] + 1)))
        self.assertNotIn(uid, str(doc(p)))

    def test_undo_redo_roundtrip(self):
        original = doc(self.paper)
        es.remove_question(self.paper, self.teacher, first_q(self.paper)["uid"])
        removed = doc(self.paper)
        ps.undo(self.paper, self.teacher)
        self.assertEqual(doc(self.refresh())["sections"], original["sections"])
        self.assertEqual(self.paper.validation_state, "VALID")
        ps.redo(self.paper, self.teacher)
        self.assertEqual(doc(self.refresh())["sections"], removed["sections"])
        with self.assertRaises(ValidationError):
            ps.redo(self.paper, self.teacher)
        ps.undo(self.paper, self.teacher)
        ps.undo(self.paper, self.teacher) if ps.can_undo(self.paper) else None
        with self.assertRaises(ValidationError):
            ps.undo(self.paper, self.teacher)

    def test_new_edit_discards_redo_branch(self):
        es.remove_question(self.paper, self.teacher, first_q(self.paper)["uid"])
        ps.undo(self.paper, self.teacher)
        self.assertTrue(ps.can_redo(self.refresh()))
        es.remove_question(self.paper, self.teacher, first_q(self.paper, 1)["uid"])
        self.assertFalse(ps.can_redo(self.refresh()))
        self.assertEqual(PaperEditEvent.objects.filter(paper=self.paper).count(), 2)

    def test_replace_question_updates_snapshot_marks_and_keeps_bank_and_history(self):
        old = first_q(self.paper, 1)
        used = {q["source_question_id"] for s in doc(self.paper)["sections"] for q in s["questions"]}
        new = Question.objects.generator_pool(self.inst).filter(qtype__code="short").exclude(pk__in=used).first()
        self.assertIsNotNone(new)
        es.replace_question(self.paper, self.teacher, old["uid"], new.pk)
        sec = doc(self.refresh())["sections"][1]
        self.assertEqual(sec["questions"][0]["source_question_id"], str(new.pk))
        self.assertEqual(sec["questions"][0]["snapshot"]["code"], new.code)
        self.assertEqual(self.paper.validation_state, "VALID")
        self.assertTrue(Question.objects.filter(pk=old["source_question_id"]).exists())
        ps.undo(self.paper, self.teacher)
        self.assertEqual(doc(self.refresh())["sections"][1]["questions"][0]["source_question_id"], old["source_question_id"])

    def test_replace_with_different_marks_changes_totals(self):
        old = first_q(self.paper, 1)           # 3-mark short question
        long_q = Question.objects.generator_pool(self.inst).filter(qtype__code="long").first()   # 5 marks
        es.replace_question(self.paper, self.teacher, old["uid"], long_q.pk)
        p = self.refresh()
        t = marking.paper_totals(doc(p))
        self.assertEqual(t["displayed_marks"], Decimal(81))        # 79 - 3 + 5
        self.assertEqual(t["attemptable_marks"], Decimal(50))      # optional section counts its 5 lowest-marked questions
        self.assertTrue(any("different marks" in i["message"] for i in p.validation_report["issues"]))
        self.assertEqual(p.validation_state, "NEEDS_ATTENTION")

    def test_cannot_add_draft_or_foreign_question_or_duplicate(self):
        draft = self.make_question(publish=False, text="Draft only for editor test?")
        sid = doc(self.paper)["sections"][1]["id"]
        with self.assertRaises(ValidationError):
            es.add_from_bank(self.paper, self.teacher, sid, draft.pk)
        foreign = self.make_question(institution=self.other, user=self.other_owner, text="Foreign question for editor test?")
        with self.assertRaises(ValidationError):
            es.add_from_bank(self.paper, self.teacher, sid, foreign.pk)
        with self.assertRaises(ValidationError):
            es.add_from_bank(self.paper, self.teacher, sid, first_q(self.paper, 1)["source_question_id"])

    def test_add_from_bank_adjusts_counts(self):
        used = {q["source_question_id"] for s in doc(self.paper)["sections"] for q in s["questions"]}
        new = Question.objects.generator_pool(self.inst).filter(qtype__code="short").exclude(pk__in=used).first()
        sid = doc(self.paper)["sections"][1]["id"]
        es.add_from_bank(self.paper, self.teacher, sid, new.pk)
        sec = doc(self.refresh())["sections"][1]
        self.assertEqual((len(sec["questions"]), sec["display_count"], sec["attempt_count"]), (9, 9, 5))
        self.assertEqual(marking.paper_totals(doc(self.paper))["attemptable_marks"], Decimal(50))

    def test_custom_question_and_save_to_bank(self):
        t = QuestionType.objects.get(code="short")
        payload, _ = parse_rich_post(self._post({"content_html": "<p>Custom <b>question</b>?</p>", "answer_html": "<p>Custom answer</p>"}))
        sid = doc(self.paper)["sections"][1]["id"]
        n_bank = Question.objects.count()
        es.add_custom(self.paper, self.teacher, sid, t, payload, "3", chapter=self.chapters[1], difficulty="EASY", save_to_bank=True)
        q = doc(self.refresh())["sections"][1]["questions"][-1]
        self.assertTrue(q["is_custom"])
        self.assertEqual(richtext.plain_text(q["snapshot"]["content"]), "Custom question?")
        self.assertEqual(Question.objects.count(), n_bank + 1)
        saved = Question.objects.get(code=q["snapshot"]["code"], bank__institution=self.inst)
        self.assertEqual(saved.status, "DRAFT")      # never auto-published

    def _post(self, data, lists=None):
        from django.http import QueryDict
        qd = QueryDict(mutable=True)
        for k, v in data.items():
            qd[k] = v
        for k, vals in (lists or {}).items():
            qd.setlist(k, vals)
        return qd

    def mcq_entry(self):
        for si, s in enumerate(doc(self.paper)["sections"]):
            for q in s["questions"]:
                if q["snapshot"]["type_code"] == "mcq":
                    return q
        raise AssertionError

    def test_edit_mcq_options_and_correct_answer(self):
        q = self.mcq_entry()
        mcq = QuestionType.objects.get(code="mcq")
        post = self._post({"content_html": "<p>Edited wording?</p>", "option_correct": "2"},
                          {"option_html": ["<p>one</p>", "<p>two</p>", "<p>three</p>", "<p>four</p>", "<p>five</p>"]})
        payload, _ = parse_rich_post(post)
        es.edit_question(self.paper, self.teacher, q["uid"], mcq, payload, "1")
        edited = next(x for s in doc(self.refresh())["sections"] for x in s["questions"] if x["uid"] == q["uid"])
        snap = edited["snapshot"]
        self.assertEqual(richtext.plain_text(snap["content"]), "Edited wording?")
        self.assertEqual([richtext.plain_text(o["content"]) for o in snap["options"]], ["one", "two", "three", "four", "five"])
        self.assertEqual([o["is_correct"] for o in snap["options"]], [False, False, True, False, False])
        self.assertEqual(self.paper.validation_state, "VALID")
        # the question bank is untouched
        bank = Question.objects.get(pk=q["source_question_id"])
        self.assertNotIn("Edited wording", richtext.plain_text(bank.current_version.content))
        self.assertEqual(bank.versions.count(), 1)
        # answer key reflects the new option
        from apps.exports.rendering import paper_context
        ctx = paper_context(self.paper, "answer_key")
        node = next(n for s in ctx["sections"] for n in s["questions"] if n["uid"] == q["uid"])
        self.assertEqual(node["correct_letter"], "C")

    def test_mcq_without_correct_option_is_invalid_and_blocks_finalization(self):
        q = self.mcq_entry()
        mcq = QuestionType.objects.get(code="mcq")
        payload, _ = parse_rich_post(self._post({"content_html": "<p>Q?</p>", "option_correct": ""}, {"option_html": ["<p>a</p>", "<p>b</p>"]}))
        es.edit_question(self.paper, self.teacher, q["uid"], mcq, payload, "1")
        p = self.refresh()
        self.assertEqual(p.validation_state, "INVALID")
        self.assertTrue(any("Exactly one correct option" in i["message"] for i in p.validation_report["issues"]))
        with self.assertRaises(ValidationError):
            ps.finalize(p, self.teacher)
        p.refresh_from_db()
        self.assertEqual(p.status, "DRAFT")

    def test_set_marks_and_subquestion_rule(self):
        uid = first_q(self.paper)["uid"]
        es.set_marks(self.paper, self.teacher, uid, "2")
        self.assertEqual(marking.paper_totals(doc(self.refresh()))["attemptable_marks"], Decimal(51))
        with self.assertRaises(ValidationError):
            es.set_marks(self.paper, self.teacher, uid, "0")
        comp = next(q for s in doc(self.paper)["sections"] for q in s["questions"] if q["snapshot"]["parts"])
        with self.assertRaises(ValidationError):
            es.set_marks(self.paper, self.teacher, comp["uid"], "5")

    def test_edit_subquestion_marks_must_match_via_totals(self):
        comp = next(q for s in doc(self.paper)["sections"] for q in s["questions"] if q["snapshot"]["parts"])
        t = QuestionType.objects.get(code="comprehension")
        post = self._post({"content_html": "<p>Read.</p>"}, {"part_label": ["a", "b"], "part_html": ["<p>x?</p>", "<p>y?</p>"],
                                                            "part_marks": ["4", "4"], "part_answer_html": ["<p>1</p>", "<p>2</p>"]})
        payload, _ = parse_rich_post(post)
        es.edit_question(self.paper, self.teacher, comp["uid"], t, payload, "10")
        updated = next(q for s in doc(self.refresh())["sections"] for q in s["questions"] if q["uid"] == comp["uid"])
        self.assertEqual(Decimal(updated["marks"]), Decimal(8))      # parts decide the marks, never a conflicting parent value
        self.assertEqual(marking.question_marks(updated), Decimal(8))

    def test_reorder_and_move_between_sections(self):
        d = doc(self.paper)
        layout = [{"section": s["id"], "questions": [q["uid"] for q in s["questions"]]} for s in d["sections"]]
        layout[0]["questions"].reverse()
        es.set_layout(self.paper, self.teacher, layout)
        self.assertEqual([q["uid"] for q in doc(self.refresh())["sections"][0]["questions"]], layout[0]["questions"])
        moved = layout[3]["questions"].pop()      # grammar question into the MCQ section
        layout[0]["questions"].append(moved)
        es.set_layout(self.paper, self.teacher, layout)
        sec = doc(self.refresh())["sections"]
        self.assertEqual((len(sec[0]["questions"]), len(sec[3]["questions"])), (11, 4))
        self.assertEqual((sec[0]["display_count"], sec[3]["display_count"]), (11, 4))
        with self.assertRaises(ValidationError):
            es.set_layout(self.paper, self.teacher, layout[:2])    # missing questions
        bad = [dict(x) for x in layout]
        bad[0]["questions"] = bad[0]["questions"] + [bad[1]["questions"][0]]
        with self.assertRaises(ValidationError):
            es.set_layout(self.paper, self.teacher, bad)

    def test_reorder_endpoint(self):
        c = self.client_for(self.teacher)
        d = doc(self.paper)
        layout = [{"section": s["id"], "questions": [q["uid"] for q in reversed(s["questions"])]} for s in d["sections"]]
        r = c.post(reverse("papers:reorder", args=[self.paper.pk]), json.dumps(layout), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        r = c.post(reverse("papers:reorder", args=[self.paper.pk]), json.dumps(layout[:1]), content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_duplicate_question(self):
        uid = first_q(self.paper, 1)["uid"]
        es.duplicate_question(self.paper, self.teacher, uid)
        sec = doc(self.refresh())["sections"][1]
        self.assertEqual(len(sec["questions"]), 9)
        self.assertTrue(sec["questions"][1]["is_custom"])
        self.assertIn("identical text", " ".join(i["message"] for i in self.paper.validation_report["issues"]))

    def test_sync_blueprint_makes_edited_paper_valid(self):
        es.remove_question(self.paper, self.teacher, first_q(self.paper)["uid"])
        self.assertEqual(self.refresh().validation_state, "INVALID")
        es.sync_blueprint(self.paper, self.teacher)
        p = self.refresh()
        self.assertEqual(p.validation_state, "VALID", p.validation_report)
        self.assertEqual(p.total_marks, Decimal(49))

    def test_section_attempt_validation(self):
        sid = doc(self.paper)["sections"][1]["id"]
        with self.assertRaises(ValidationError):
            es.edit_section(self.paper, self.teacher, sid, attempt_count="99")
        es.edit_section(self.paper, self.teacher, sid, attempt_count="4", title="Short Qs")
        self.assertEqual(self.refresh().validation_state, "INVALID")   # 49 attemptable marks

    def test_action_endpoint_htmx_partial(self):
        c = self.client_for(self.teacher)
        uid = first_q(self.paper)["uid"]
        r = c.post(reverse("papers:action", args=[self.paper.pk]), {"op": "remove", "uid": uid}, HTTP_HX_REQUEST="true")
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('id="editor"', html)
        self.assertNotIn(uid, html)
        self.assertIn("do not match the required total", html)
        r = c.post(reverse("papers:action", args=[self.paper.pk]), {"op": "undo"}, HTTP_HX_REQUEST="true")
        self.assertIn(uid, r.content.decode())
        r = c.post(reverse("papers:action", args=[self.paper.pk]), {"op": "nonsense"}, HTTP_HX_REQUEST="true")
        self.assertIn("Unknown action", r.content.decode())

    def test_editor_pages_render(self):
        c = self.client_for(self.teacher)
        self.assertContains(c.get(reverse("papers:editor", args=[self.paper.pk])), "Paper settings")
        uid = first_q(self.paper)["uid"]
        self.assertContains(c.get(reverse("papers:edit_modal", args=[self.paper.pk, uid])), "Edit question")
        sid = doc(self.paper)["sections"][0]["id"]
        self.assertContains(c.get(reverse("papers:custom_modal", args=[self.paper.pk]) + f"?section={sid}"), "Add custom question")
        self.assertContains(c.get(reverse("papers:picker", args=[self.paper.pk]) + f"?section={sid}&qtype=mcq"), "Add from question bank")


class FinalizationTests(ITGTestCase):
    def test_finalize_freezes_paper_and_bank_edits_do_not_change_it(self):
        paper = self.generate(seed=31)
        ps.finalize(paper, self.teacher)
        paper.refresh_from_db()
        self.assertEqual(paper.status, "FINAL")
        self.assertTrue(paper.content_hash)
        frozen = doc(paper)
        with self.assertRaises(PermissionDenied):
            es.remove_question(paper, self.teacher, frozen["sections"][0]["questions"][0]["uid"])
        with self.assertRaises(PermissionDenied):
            ps.undo(paper, self.teacher)
        bank_q = Question.objects.get(pk=frozen["sections"][0]["questions"][0]["source_question_id"])
        from apps.question_bank import services as qs
        qs.update_question(user=self.owner, institution=self.inst, question=bank_q, qtype=bank_q.qtype,
                           payload={"content": richtext.from_plain("CHANGED LATER"), "marks": 1, "answer": None, "explanation": None, "rubric": [], "parts": [],
                                    "options": [{"content": richtext.from_plain("a"), "is_correct": True}, {"content": richtext.from_plain("b"), "is_correct": False}]},
                           meta={"chapter": bank_q.chapter})
        self.assertEqual(doc(paper), frozen)
        from apps.exports.rendering import render_html
        self.assertNotIn("CHANGED LATER", render_html(paper, "question_paper"))

    def test_finalize_snapshots_identity_and_design(self):
        paper = self.generate(seed=32)
        paper.design = dict(paper.design, institution_name_override="Override Name")
        paper.save()
        ps.finalize(paper, self.teacher)
        self.inst.name = "Renamed Later"
        self.inst.save()
        paper.refresh_from_db()
        from apps.exports.rendering import render_html
        html = render_html(paper, "question_paper")
        self.assertIn("Override Name", html)
        self.assertNotIn("Renamed Later", html)

    def test_edit_finalized_creates_new_draft_revision(self):
        paper = self.generate(seed=33)
        ps.finalize(paper, self.teacher)
        paper.refresh_from_db()
        rev = ps.create_revision(paper, self.teacher)
        self.assertEqual((rev.status, rev.revision_number, rev.lineage, rev.parent_id), ("DRAFT", 2, paper.lineage, paper.pk))
        self.assertEqual(doc(rev)["sections"][0]["questions"][0]["snapshot"], doc(paper)["sections"][0]["questions"][0]["snapshot"])
        self.assertNotEqual(doc(rev)["sections"][0]["id"], doc(paper)["sections"][0]["id"])
        es.remove_question(rev, self.teacher, doc(rev)["sections"][0]["questions"][0]["uid"])
        self.assertEqual(len(doc(paper)["sections"][0]["questions"]), 10)      # original untouched
        with self.assertRaises(ValidationError):
            ps.create_revision(paper, self.teacher)        # one open draft at a time
        paper.refresh_from_db()
        self.assertEqual(paper.status, "FINAL")

    def test_finalize_requires_permission(self):
        paper = self.generate(seed=34)
        r = self.client_for(self.reviewer).post(reverse("papers:finalize", args=[paper.pk]))
        self.assertEqual(r.status_code, 403)
        r = self.client_for(self.teacher).post(reverse("papers:finalize", args=[paper.pk]))
        self.assertEqual(r.status_code, 302)
        paper.refresh_from_db()
        self.assertEqual(paper.status, "FINAL")
