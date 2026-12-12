from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.generator import services as gs
from apps.generator.engine import diagnostics, solver
from apps.generator.engine.candidates import Candidate, spec_from_dict
from apps.generator.engine.validator import validate_selection
from apps.papers import marking, services as ps
from apps.question_bank.models import Question, Status

from .base import ITGTestCase


def questions_of(paper):
    return [q for s in ps.serialize(paper)["sections"] for q in s["questions"]]


class GenerationTests(ITGTestCase):
    def test_exact_marks_and_section_structure(self):
        paper = self.generate()
        doc = ps.serialize(paper)
        t = marking.paper_totals(doc)
        self.assertEqual(t["attemptable_marks"], Decimal(50))
        self.assertEqual(t["displayed_marks"], Decimal(79))   # 10 + 8*3 + 4*10 + 5
        self.assertEqual([len(s["questions"]) for s in doc["sections"]], [10, 8, 4, 5])
        self.assertEqual([s["attempt_count"] for s in doc["sections"]], [10, 5, 2, 5])
        self.assertEqual(paper.validation_state, "VALID", paper.validation_report)
        self.assertEqual(paper.generation_report["verification"]["status"], "VALID")

    def test_section_types_and_marks_respected(self):
        paper = self.generate()
        doc = ps.serialize(paper)
        mcq_types = {q["snapshot"]["type_code"] for q in doc["sections"][0]["questions"]}
        self.assertEqual(mcq_types, {"mcq"})
        self.assertTrue(all(Decimal(q["marks"]) == 3 for q in doc["sections"][1]["questions"]))
        self.assertTrue(all(q["snapshot"]["type_code"] in {"essay", "comprehension", "letter", "application"} for q in doc["sections"][2]["questions"]))

    def test_no_duplicate_questions_text_or_passages(self):
        for seed in range(5):
            paper = self.generate(seed=seed)
            qs = questions_of(paper)
            ids = [q["source_question_id"] for q in qs]
            self.assertEqual(len(ids), len(set(ids)))
            texts = [q["snapshot"]["content"]["content"][0]["content"][0]["text"] for q in qs if q["snapshot"]["content"]["content"][0].get("content")]
            self.assertEqual(len(texts), len(set(texts)))
            passages = [q["snapshot"]["passage"]["id"] for q in qs if q["snapshot"].get("passage")]
            self.assertEqual(len(passages), len(set(passages)))

    def test_same_seed_reproduces_and_different_seed_varies(self):
        a = [q["source_question_id"] for q in questions_of(self.generate(seed=5))]
        b = [q["source_question_id"] for q in questions_of(self.generate(seed=5))]
        c = [q["source_question_id"] for q in questions_of(self.generate(seed=6))]
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_snapshot_is_independent_of_bank_edits(self):
        paper = self.generate()
        q0 = questions_of(paper)[0]
        before = ps.serialize(paper)
        bank_q = Question.objects.get(pk=q0["source_question_id"])
        from apps.question_bank import richtext, services as qs
        qs.update_question(user=self.owner, institution=self.inst, question=bank_q, qtype=bank_q.qtype,
                           payload={"content": richtext.from_plain("COMPLETELY CHANGED"), "marks": bank_q.marks,
                                    "options": [{"content": richtext.from_plain("x"), "is_correct": True}, {"content": richtext.from_plain("y"), "is_correct": False}]
                                    if bank_q.qtype.uses_options else [], "answer": richtext.from_plain("z"), "parts": [], "rubric": []},
                           meta={"chapter": bank_q.chapter}, note="edit")
        after = ps.serialize(paper)
        self.assertEqual(before["sections"], after["sections"])
        self.assertNotIn("COMPLETELY CHANGED", str(after))

    def test_multiple_chapters_and_hard_chapter_weight(self):
        ch = self.chapters
        weights = [{"chapter": str(ch[2].pk), "percent": "35", "hard": True, "tolerance": 10},
                   {"chapter": str(ch[1].pk), "percent": "30", "hard": False, "tolerance": 15}]
        paper = self.generate(chapter_weights=weights, seed=3)
        doc = ps.serialize(paper)
        marks_by_ch = {}
        for s in doc["sections"]:
            for q in s["questions"]:
                cid = q["snapshot"]["chapter_id"]
                marks_by_ch[cid] = marks_by_ch.get(cid, 0) + marking.question_marks(q)
        displayed = marking.paper_totals(doc)["displayed_marks"]
        share = marks_by_ch.get(str(ch[2].pk), 0) / displayed * 100
        self.assertLessEqual(abs(share - 35), 10, share)
        self.assertGreaterEqual(len([k for k, v in marks_by_ch.items() if v]), 2)

    def test_difficulty_distribution_hard_rule(self):
        paper = self.generate(difficulty={"EASY": 40, "MEDIUM": 40, "HARD": 20}, difficulty_hard=True, difficulty_tolerance=15, seed=9)
        doc = ps.serialize(paper)
        by = {}
        for s in doc["sections"]:
            for q in s["questions"]:
                by[q["snapshot"]["difficulty"]] = by.get(q["snapshot"]["difficulty"], 0) + marking.question_marks(q)
        total = sum(by.values())
        for d, pct in (("EASY", 40), ("MEDIUM", 40), ("HARD", 20)):
            self.assertLessEqual(abs(by.get(d, 0) / total * 100 - pct), 15 + 0.01, (d, by))
        self.assertNotEqual(paper.validation_state, "INVALID")

    def test_optional_questions_attemptable_vs_displayed(self):
        paper = self.generate()
        t = marking.paper_totals(ps.serialize(paper))
        self.assertGreater(t["displayed_marks"], t["attemptable_marks"])
        self.assertTrue(t["sections"][1]["optional"] and t["sections"][2]["optional"])
        self.assertFalse(t["sections"][0]["optional"])

    def test_insufficient_questions_explained(self):
        bp = self.blueprint()
        bp["sections"][0]["displayed"] = bp["sections"][0]["attempt"] = 30   # only 18 MCQs exist
        bp["total_marks"] = "70"
        with self.assertRaises(gs.GenerationError) as cm:
            gs.generate_paper(institution=self.inst, user=self.teacher, bp=bp, seed=1)
        text = cm.exception.text
        self.assertIn("Unable to generate the requested paper", text)
        self.assertIn("Section A: MCQs", text)
        self.assertIn("Required: 30 question(s)", text)
        self.assertIn("Available eligible: 18 question(s)", text)
        self.assertEqual(cm.exception.problems[0]["scope"], "section")

    def test_hard_chapter_requirement_reports_marks(self):
        weights = [{"chapter": str(self.chapters[1].pk), "percent": "95", "hard": True, "tolerance": 2}]
        with self.assertRaises(gs.GenerationError) as cm:
            self.generate(chapter_weights=weights)
        self.assertIn("Chapter:", cm.exception.text)
        self.assertIn("Available eligible marks", cm.exception.text)

    def test_unpublished_and_other_institution_questions_never_used(self):
        Question.objects.filter(bank__institution=self.inst, qtype__code="mcq", status=Status.PUBLISHED).exclude(
            pk__in=list(Question.objects.filter(bank__institution=self.inst, qtype__code="mcq").values_list("pk", flat=True)[:6])
        ).update(status=Status.DRAFT)
        foreign = self.make_question(institution=self.other, user=self.other_owner, qtype="mcq", marks=1,
                                     text="Foreign private mcq text?", answer="", options=[
                                         {"content": __import__("apps.question_bank.richtext", fromlist=["x"]).from_plain("a"), "is_correct": True},
                                         {"content": __import__("apps.question_bank.richtext", fromlist=["x"]).from_plain("b"), "is_correct": False}])
        with self.assertRaises(gs.GenerationError):  # 6 own + 3 shared = 9 < 10
            self.generate()
        bp = self.blueprint()
        bp["sections"][0]["displayed"] = bp["sections"][0]["attempt"] = 9
        bp["total_marks"] = "49"
        paper = gs.generate_paper(institution=self.inst, user=self.teacher, bp=bp, seed=2)
        ids = {q["source_question_id"] for q in questions_of(paper)}
        self.assertNotIn(str(foreign.pk), ids)
        eligible = set(str(i) for i in Question.objects.generator_pool(self.inst).values_list("pk", flat=True))
        self.assertTrue(ids <= eligible)

    def test_invalid_blueprint_rejected(self):
        with self.assertRaises(ValidationError) as cm:
            self.generate(total_marks="60")
        self.assertIn("must equal total marks", " ".join(cm.exception.messages))
        bad = self.blueprint()
        bad["sections"][1]["attempt"] = 9
        with self.assertRaises(ValidationError):
            gs.generate_paper(institution=self.inst, user=self.teacher, bp=bad)

    def test_reuse_exclude_policy(self):
        first = self.generate(seed=1)
        used = {q["source_question_id"] for q in questions_of(first)}
        bp = self.blueprint(reuse_policy="EXCLUDE", total_marks="5")
        bp["sections"] = [dict(bp["sections"][0], displayed=5, attempt=5)]   # 18 MCQs exist, 10 were used
        paper = gs.generate_paper(institution=self.inst, user=self.teacher, bp=bp, seed=2)
        self.assertFalse(used & {q["source_question_id"] for q in questions_of(paper)})
        with self.assertRaises(gs.GenerationError):   # asking for 10 fresh MCQs: only 8 unused remain
            gs.generate_paper(institution=self.inst, user=self.teacher, bp=self.blueprint(reuse_policy="EXCLUDE"), seed=2)

    def test_wizard_end_to_end(self):
        c = self.client_for(self.teacher)
        url = "/generator/"
        c.get(url + "?new=1")
        r = c.post(url, {"step": 1, "action": "next", "curriculum_subject": str(self.cs.pk), "exam_title": "Wizard Test", "name": "Wizard BP", "language": "EN"})
        self.assertEqual(r.status_code, 302)
        r = c.post(url, {"step": 2, "action": "next", "chapters": [str(x.pk) for x in self.chapters.values()]})
        r = c.post(url, {"step": 3, "action": "next", "total_marks": "50", "duration_minutes": "90", "instructions": ""})
        r = c.post(url, {"step": 4, "action": "next", "diff_EASY": "30", "diff_MEDIUM": "50", "diff_HARD": "20", "difficulty_tolerance": "15",
                         "reuse_policy": "ALLOW", "reuse_window_days": "90"})
        sec = {"step": 5, "action": "next"}
        for i, s in enumerate(self.blueprint()["sections"]):
            sec.update({f"sec_title_{i}": s["title"], f"sec_instr_{i}": s["instructions"], f"sec_qtypes_{i}": s["qtypes"],
                        f"sec_marks_{i}": s["marks_per_question"], f"sec_disp_{i}": s["displayed"], f"sec_att_{i}": s["attempt"]})
        r = c.post(url, sec)
        self.assertEqual(r.status_code, 302)
        page = c.get(url + "?step=6").content.decode()
        self.assertIn("Question availability", page)
        r = c.post(url, {"step": 7, "action": "generate", "name": "Wizard BP", "exam_title": "Wizard Test", "save_blueprint": "on", "seed": "4"})
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.assertIn("/papers/", r["Location"])
        from apps.blueprints.models import PaperBlueprint
        self.assertTrue(PaperBlueprint.objects.filter(institution=self.inst, name="Wizard BP").exists())

    def test_wizard_blocks_invalid_section_totals(self):
        c = self.client_for(self.teacher)
        c.get("/generator/?new=1")
        c.post("/generator/", {"step": 1, "action": "next", "curriculum_subject": str(self.cs.pk), "name": "X", "language": "EN"})
        c.post("/generator/", {"step": 2, "action": "next", "chapters": [str(self.chapters[1].pk)]})
        c.post("/generator/", {"step": 3, "action": "next", "total_marks": "50", "duration_minutes": "60"})
        page = c.get("/generator/?step=6").content.decode()
        self.assertIn("must equal total marks", page)


class EngineUnitTests(ITGTestCase):
    def spec(self, **kw):
        bp = {"total_marks": "4", "chapters": ["c1", "c2"], "difficulty": {}, "chapter_weights": [], "reuse_policy": "ALLOW",
              "sections": [{"title": "S", "qtypes": ["mcq"], "marks_per_question": "2", "displayed": 2, "attempt": 2}]}
        bp.update(kw)
        return spec_from_dict(bp)

    def cands(self, n, **kw):
        return [Candidate(id=f"q{i}", code=f"Q{i}", qtype="mcq", marks=Decimal(2), difficulty="EASY", chapter_id="c1", **kw) for i in range(n)]

    def test_local_solver_picks_exactly_required(self):
        r = solver.solve(self.spec(), self.cands(5), seed=1, backend="local")
        self.assertEqual(r.status, "FEASIBLE")
        self.assertEqual(len(r.selection[0]), 2)

    def test_precheck_infeasible_and_diagnostics(self):
        spec = self.spec()
        r = solver.solve(spec, self.cands(1), seed=1, backend="local")
        self.assertEqual(r.status, "INFEASIBLE")
        probs = diagnostics.diagnose(spec, self.cands(1))
        self.assertIn("Available eligible: 1 question(s)", probs[0]["message"])

    def test_identical_text_candidates_not_both_selected(self):
        cs = [Candidate(id=f"q{i}", code=f"Q{i}", qtype="mcq", marks=Decimal(2), difficulty="EASY", chapter_id="c1", dup_key="same") for i in range(2)]
        cs += [Candidate(id="q9", code="Q9", qtype="mcq", marks=Decimal(2), difficulty="EASY", chapter_id="c1", dup_key="other")]
        r = solver.solve(self.spec(), cs, seed=1, backend="local")
        self.assertEqual(sorted(c.dup_key for c in r.selection[0]), ["other", "same"])

    def test_same_passage_not_selected_twice(self):
        cs = [Candidate(id=f"q{i}", code=f"Q{i}", qtype="mcq", marks=Decimal(2), difficulty="EASY", chapter_id="c1", passage_id="p1") for i in range(3)]
        cs += [Candidate(id="q9", code="Q9", qtype="mcq", marks=Decimal(2), difficulty="EASY", chapter_id="c1")]
        r = solver.solve(self.spec(), cs, seed=1, backend="local")
        self.assertEqual(len({c.passage_id for c in r.selection[0] if c.passage_id}), 1)

    def test_validator_detects_bad_selections(self):
        spec = self.spec()
        c = self.cands(3)
        rep = validate_selection(spec, [[c[0], c[0]]])
        self.assertEqual(rep["status"], "INVALID")
        rep = validate_selection(spec, [[c[0]]])
        self.assertEqual(rep["status"], "INVALID")
        rep = validate_selection(spec, [[c[0], c[1]]])
        self.assertEqual(rep["status"], "VALID")
        wrong = Candidate(id="w", code="W", qtype="short", marks=Decimal(2), difficulty="EASY", chapter_id="c1")
        self.assertEqual(validate_selection(spec, [[c[0], wrong]])["status"], "INVALID")

    def test_marks_difference_excluded(self):
        odd = [Candidate(id="o", code="O", qtype="mcq", marks=Decimal(3), difficulty="EASY", chapter_id="c1")]
        r = solver.solve(self.spec(), odd + self.cands(1), seed=1, backend="local")
        self.assertEqual(r.status, "INFEASIBLE")
