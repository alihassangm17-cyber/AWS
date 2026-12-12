import io
import zipfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.imports import ai, extractors, services as imp, validators, xlsx_io
from apps.imports.models import BatchStatus
from apps.question_bank import richtext
from apps.question_bank.models import Question, Status

from .base import PNG, ITGTestCase

HDR = validators.REQUIRED_HEADERS


def row(**kw):
    base = {h: "" for h in HDR}
    base.update({"class": "Class 9", "subject": "English", "chapter": "2", "topic": "Tenses", "question_type": "mcq", "difficulty": "EASY",
                 "marks": "1", "language": "EN", "rights_status": "ORIGINAL"})
    base.update(kw)
    return [base[h] for h in HDR]


def csv_bytes(rows):
    import csv
    buf = io.StringIO()
    csv.writer(buf).writerows([HDR] + rows)
    return buf.getvalue().encode()


class ImportBase(ITGTestCase):
    def upload(self, name, data, **defaults):
        d = {"rights_status": "ORIGINAL", **defaults}
        return imp.ingest_upload(institution=self.inst, user=self.teacher, uploaded_file=SimpleUploadedFile(name, data), defaults=d)

    def issues(self, batch):
        out = {}
        for i in batch.issues.all():
            out.setdefault(i.row_number, []).append((i.level, i.field, i.message))
        return out


class SpreadsheetImportTests(ImportBase):
    def test_xlsx_roundtrip_reader_writer(self):
        rows = [["a", "b"], ["1", "x & <y>"], ["", "ünï"]]
        self.assertEqual(xlsx_io.read_xlsx(xlsx_io.write_xlsx(rows)), rows)

    def test_template_download_is_importable(self):
        c = self.client_for(self.teacher)
        r = c.get(reverse("imports:template", args=["xlsx"]))
        self.assertEqual(r.status_code, 200)
        table = xlsx_io.read_xlsx(r.content)
        self.assertEqual(table[0], HDR)
        batch = self.upload("template.xlsx", r.content)
        self.assertEqual(batch.status, BatchStatus.UPLOADED)
        imp.validate_batch(batch)
        errs = [i.message for i in batch.issues.filter(level="ERROR")]
        self.assertEqual(len(errs), 1, errs)      # only the example's topic ("Grammar") is absent from the demo chapter
        self.assertIn("Topic 'Grammar'", errs[0])
        self.assertEqual(batch.rows[0]["option_d"] if "option_d" in batch.rows[0] else batch.rows[0]["option_d"], "gone")
        self.assertEqual(batch.rows[0]["correct_option"], "b")
        self.assertEqual(c.get(reverse("imports:template", args=["csv"])).status_code, 200)

    def test_full_workflow_csv(self):
        good = row(question_code="IMP-1", question_content="Pick the noun: run, table, quickly, soft.", option_a="run", option_b="table",
                   option_c="quickly", option_d="soft", correct_option="b", topic="Parts of Speech")
        bad_chapter = row(question_code="IMP-2", chapter="99", question_content="Bad chapter question?", option_a="a", option_b="b", correct_option="a")
        no_answer = row(question_code="IMP-3", question_type="short", marks="3", question_content="Define a verb in your own words please.")
        no_correct = row(question_code="IMP-4", question_content="Which is a colour? red, run.", option_a="red", option_b="run")
        dup_existing = row(question_code="IMP-5", question_content="The synonym of 'big' is ___.", option_a="small", option_b="large",
                           option_c="thin", option_d="tiny", correct_option="b", chapter="3", topic="Vocabulary")
        dup_in_file = row(question_code="IMP-6", question_content="Pick the noun: run, table, quickly, soft.", option_a="run", option_b="table",
                          option_c="quickly", option_d="soft", correct_option="b", topic="Parts of Speech")
        bad_type = row(question_code="IMP-7", question_type="poem", question_content="x?", option_a="a", option_b="b", correct_option="a")
        bad_diff = row(question_code="IMP-8", difficulty="IMPOSSIBLE", question_content="Another valid looking question?", option_a="a", option_b="b", correct_option="a")
        short_ok = row(question_code="IMP-9", question_type="short", marks="3", question_content="Explain what an adjective does in a sentence.",
                       answer="It describes a noun.", solution="Adjectives modify nouns.")
        batch = self.upload("q.csv", csv_bytes([good, bad_chapter, no_answer, no_correct, dup_existing, dup_in_file, bad_type, bad_diff, short_ok]),
                            curriculum_subject=str(self.cs.pk))
        imp.validate_batch(batch)
        batch.refresh_from_db()
        iss = self.issues(batch)
        status = {r["_row_number"]: r["_v"]["status"] for r in batch.rows}
        self.assertEqual(status[2], "ok")
        self.assertEqual(status[3], "error")
        self.assertTrue(any("Chapter '99' does not exist" in m for _, _, m in iss[3]))
        self.assertTrue(any("Expected answer is missing" in m for _, _, m in iss[4]))
        self.assertTrue(any(f == "correct_option" for _, f, _ in iss[5]))
        self.assertTrue(any("Likely duplicate of existing question" in m for _, _, m in iss[6]))
        self.assertTrue(any("Duplicate of row 2" in m for _, _, m in iss[7]))
        self.assertTrue(any("Unknown question type" in m for _, _, m in iss[8]))
        self.assertTrue(any("Difficulty must be" in m for _, _, m in iss[9]))
        self.assertEqual(status[10], "ok")
        # duplicates are not included by default; errors never are
        included = {r["_row_number"] for r in batch.rows if r["_include"]}
        self.assertEqual(included, {2, 10})
        before = Question.objects.count()
        created, failed = imp.commit_batch(batch, self.teacher)
        self.assertEqual((created, failed), (2, []))
        self.assertEqual(Question.objects.count(), before + 2)
        q = Question.objects.get(code="IMP-1")
        self.assertEqual(q.status, Status.DRAFT)                    # never auto-published
        self.assertEqual(q.provenance, "INSTITUTION_UPLOADED")
        self.assertEqual(q.rights_status, "ORIGINAL")
        self.assertEqual(q.source.original_filename, "q.csv")
        self.assertEqual([o.is_correct for o in q.current_version.options.all()], [False, True, False, False])
        self.assertEqual(richtext.plain_text(Question.objects.get(code="IMP-9").current_version.answer), "It describes a noun.")
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.IMPORTED)
        with self.assertRaises(ValidationError):
            imp.commit_batch(batch, self.teacher)                   # cannot import twice

    def test_correct_row_then_import(self):
        batch = self.upload("fix.csv", csv_bytes([row(question_code="FIX-1", chapter="42", question_content="Fixable question text here?",
                                                       option_a="a", option_b="b", correct_option="a")]), curriculum_subject=str(self.cs.pk))
        imp.validate_batch(batch)
        self.assertEqual(batch.rows[0]["_v"]["status"], "error")
        c = self.client_for(self.teacher)
        c.post(reverse("imports:row", args=[batch.pk, 2]), {"chapter": "2", "topic": "Tenses"})
        batch.refresh_from_db()
        self.assertEqual(batch.rows[0]["_v"]["status"], "ok")
        c.post(reverse("imports:commit", args=[batch.pk]), {"selection_submitted": "1", "include": ["2"]})
        self.assertEqual(Question.objects.get(code="FIX-1").chapter.number, 2)

    def test_column_mapping_step(self):
        data = b"Code,Grade,Subj,Unit,Kind,Stem,Level,Pts,Answer\nM-1,9,English,2,short,Define a pronoun please.,easy,2,A word that replaces a noun.\n"
        batch = self.upload("mapped.csv", data, curriculum_subject=str(self.cs.pk))
        self.assertNotIn("question_content", batch.mapping)
        c = self.client_for(self.teacher)
        c.post(reverse("imports:mapping", args=[batch.pk]), {"map_question_code": "Code", "map_class": "Grade", "map_subject": "Subj", "map_chapter": "Unit",
                                                             "map_question_type": "Kind", "map_question_content": "Stem", "map_difficulty": "Level",
                                                             "map_marks": "Pts", "map_answer": "Answer"})
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.VALIDATED)
        self.assertEqual(batch.rows[0]["_v"]["status"], "ok")
        self.assertEqual(batch.issues.filter(level="ERROR").count(), 0)

    def test_zip_package_with_images(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            rows = [row(question_code="IMG-1", question_content="What is shown in the picture?", question_type="short", marks="3", answer="A dot."),
                    row(question_code="IMG-2", question_content="Missing picture?", question_type="short", marks="3", answer="x")]
            body = csv_bytes([r + [img] for r, img in zip(rows, ("pic.png", "nope.png"))]).decode().replace(",".join(HDR), ",".join(HDR) + ",image", 1)
            f.writestr("questions.csv", body)
            f.writestr("pic.png", PNG)
        batch = self.upload("pkg.zip", z.getvalue(), curriculum_subject=str(self.cs.pk))
        self.assertEqual(batch.status, BatchStatus.UPLOADED, batch.message)
        imp.validate_batch(batch)
        status = {r["_row_number"]: r["_v"]["status"] for r in batch.rows}
        self.assertEqual(status, {2: "ok", 3: "error"})
        imp.commit_batch(batch, self.teacher)
        q = Question.objects.get(code="IMG-1")
        self.assertIn("image", str(q.current_version.content))
        from apps.institutions.models import MediaAsset
        asset_id = q.current_version.content["content"][-1]["content"][0]["attrs"]["asset_id"]
        self.assertTrue(MediaAsset.objects.filter(pk=asset_id, institution=self.inst, kind="QUESTION_IMAGE").exists())

    def test_zip_must_have_single_spreadsheet_and_rejects_unknown_types(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.csv", "x")
            f.writestr("b.csv", "x")
        self.assertEqual(self.upload("bad.zip", z.getvalue()).status, BatchStatus.FAILED)
        with self.assertRaises(ValidationError):
            self.upload("evil.exe", b"MZ")
        self.assertEqual(self.upload("empty.csv", b"").status, BatchStatus.FAILED)

    def test_batches_are_institution_scoped(self):
        batch = self.upload("q.csv", csv_bytes([row(question_content="Scoped?", option_a="a", option_b="b", correct_option="a")]))
        c = self.client_for(self.other_owner)
        self.assertEqual(c.get(reverse("imports:detail", args=[batch.pk])).status_code, 404)
        self.assertEqual(c.post(reverse("imports:commit", args=[batch.pk])).status_code, 404)

    def test_upload_view_and_detail_render(self):
        c = self.client_for(self.teacher)
        r = c.post(reverse("imports:list"), {"file": SimpleUploadedFile("q.csv", csv_bytes([row(question_code="V-1", question_content="View import?",
                                                                                              option_a="a", option_b="b", correct_option="a")])),
                                             "curriculum_subject": str(self.cs.pk), "rights_status": "ORIGINAL"})
        self.assertEqual(r.status_code, 302)
        page = c.get(r["Location"]).content.decode()
        self.assertIn("Map columns", page)
        self.assertIn("q.csv", page)


def make_docx(paragraphs):
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


class DocumentImportTests(ImportBase):
    LINES = ["Section A", "1. Choose the correct verb: She ___ every day.", "(a) walk", "(b) walks", "(c) walking", "(d) walked", "Answer: B",
             "2. Which word is an adjective?", "A. quickly", "B. blue", "C. run", "D. under",
             "Read the following passage:", "The sun rises in the east and sets in the west. Farmers wake early.",
             "3. In which direction does the sun rise?", "Ans: In the east.", "4. What do farmers do early?"]

    def test_docx_extraction_segments_questions_options_and_passage(self):
        batch = self.upload("paper.docx", make_docx(self.LINES), curriculum_subject=str(self.cs.pk))
        self.assertEqual(batch.status, BatchStatus.UPLOADED, batch.message)
        rows = batch.rows
        self.assertEqual(len(rows), 4)
        self.assertEqual((rows[0]["option_b"], rows[0]["correct_option"]), ("walks", "b"))
        self.assertEqual(rows[1]["option_b"], "blue")
        self.assertIn("rises in the east", rows[2]["passage_text"])
        self.assertEqual(rows[2]["answer"], "In the east.")
        self.assertEqual(rows[1].get("correct_option"), None)       # no answer in source -> none invented

    def test_docx_import_marks_questions_as_extracted_drafts_with_issues(self):
        batch = self.upload("paper.docx", make_docx(self.LINES), curriculum_subject=str(self.cs.pk))
        # extracted rows have no chapter: user must supply it
        self.assertTrue(all(not validators.get(r, batch.mapping, "chapter") for r in batch.rows))
        for r in batch.rows:
            r["chapter"] = "1"
            r["question_type"] = r.get("question_type") or "short"
            r["marks"] = "3" if r["question_type"] == "short" else "1"
        batch.mapping.update({"chapter": "chapter", "marks": "marks"})
        batch.headers += ["chapter", "marks"]
        batch.save()
        imp.validate_batch(batch)
        iss = self.issues(batch)
        self.assertTrue(any("Correct option is missing" in m for _, _, m in iss.get(2, [])))   # Q2 had no answer in the document
        self.assertTrue(any("Expected answer is missing" in m for _, _, m in iss.get(4, [])))
        created, _ = imp.commit_batch(batch, self.teacher)
        self.assertEqual(created, 2)
        qs = Question.objects.filter(source__original_filename="paper.docx")
        self.assertEqual({q.provenance for q in qs}, {"EXTRACTED"})
        self.assertEqual({q.status for q in qs}, {Status.DRAFT})
        self.assertTrue(all(q.source_note == "" or "page" in q.source_note for q in qs))

    def test_invalid_docx_rejected_and_scanned_pdf_not_silently_imported(self):
        b = self.upload("bad.docx", b"not a zip")
        self.assertEqual(b.status, BatchStatus.UNSUPPORTED)
        self.assertEqual(b.rows, [])
        p = self.upload("scan.pdf", b"%PDF-1.4\n%scanned image only\n")
        self.assertEqual(p.status, BatchStatus.UNSUPPORTED)
        self.assertEqual(p.rows, [])
        self.assertTrue(p.message)
        with self.assertRaises(ValidationError):
            imp.validate_batch(p)

    def test_scanned_pdf_with_pymupdf_reports_ocr_required(self):
        class Page:
            def get_text(self, _): return ""
        class Doc:
            page_count = 2
            def __iter__(self): return iter([Page(), Page()])
        fake = mock.MagicMock()
        fake.open.return_value = Doc()
        with mock.patch.dict("sys.modules", {"fitz": fake}):
            with self.assertRaises(extractors.Unsupported) as cm:
                extractors.pdf_lines(b"%PDF")
        self.assertIn("scanned", str(cm.exception))
        self.assertIn("OCR", str(cm.exception))

    def test_text_pdf_with_pymupdf_extracts_with_page_references(self):
        class Page:
            def __init__(self, t): self.t = t
            def get_text(self, _): return self.t
        class Doc:
            page_count = 2
            def __iter__(self): return iter([Page("1. First question on page one that is long enough to count as text?\n" + "x" * 60),
                                              Page("2. Second question on page two with enough characters to be text?\n" + "y" * 60)])
        fake = mock.MagicMock()
        fake.open.return_value = Doc()
        with mock.patch.dict("sys.modules", {"fitz": fake}):
            lines = extractors.pdf_lines(b"%PDF")
        rows = extractors.segment_questions(lines)
        self.assertEqual([r["_page"] for r in rows], [1, 2])
        self.assertEqual(rows[1]["source"], "page 2")


class AIImportTests(ImportBase):
    class FakeProvider(ai.AIProvider):
        name = "fake"

        def extract(self, text):
            return [{"question_content": "Which is a noun?", "question_type": "mcq", "option_a": "run", "option_b": "table", "correct_option": "b",
                     "suggested_chapter": "2", "difficulty": "EASY", "marks": "1"},
                    {"question_content": "Define a verb.", "question_type": "short", "answer": "An invented answer not in the source.", "marks": "3",
                     "suggested_chapter": "2"}]

    SOURCE = ["1. Which is a noun? (a) run (b) table", "2. Define a verb."]

    def test_ai_requires_configuration(self):
        with self.assertRaises(extractors.Unsupported):
            ai.ai_extract("text")        # no provider configured: application still works without AI
        b = imp.ingest_upload(institution=self.inst, user=self.teacher, defaults={"curriculum_subject": str(self.cs.pk)}, use_ai=True,
                              uploaded_file=SimpleUploadedFile("src.docx", make_docx(self.SOURCE)))
        self.assertEqual(b.status, BatchStatus.UNSUPPORTED)
        self.assertIn("not configured", b.message)

    def test_ai_rows_are_drafts_and_invented_answers_cleared(self):
        with mock.patch.object(ai, "get_provider", return_value=self.FakeProvider()):
            b = imp.ingest_upload(institution=self.inst, user=self.teacher, defaults={"curriculum_subject": str(self.cs.pk), "rights_status": "ORIGINAL"},
                                  use_ai=True, uploaded_file=SimpleUploadedFile("src.docx", make_docx(self.SOURCE)))
        self.assertEqual(b.status, BatchStatus.UPLOADED, b.message)
        self.assertEqual(b.rows[0]["correct_option"], "")            # source never stated the correct option
        self.assertEqual(b.rows[1]["answer"], "")                    # invented answer removed
        imp.validate_batch(b)
        iss = self.issues(b)
        self.assertTrue(any("AI-assisted draft" in m for _, _, m in iss[1]))
        self.assertTrue(all(r["_v"]["status"] == "error" for r in b.rows))      # nothing importable without a real answer
        self.assertEqual(imp.commit_batch(b, self.teacher)[0], 0)

    def test_ai_answer_present_in_source_is_kept_and_marked_ai_draft(self):
        src = ["1. Which is a noun? (a) run (b) table", "Answer: B", "2. Define a verb."]
        with mock.patch.object(ai, "get_provider", return_value=self.FakeProvider()):
            b = imp.ingest_upload(institution=self.inst, user=self.teacher, defaults={"curriculum_subject": str(self.cs.pk), "rights_status": "ORIGINAL"},
                                  use_ai=True, uploaded_file=SimpleUploadedFile("src2.docx", make_docx(src)))
        self.assertEqual(b.rows[0]["correct_option"], "b")
        imp.validate_batch(b)
        created, _ = imp.commit_batch(b, self.teacher)
        self.assertEqual(created, 1)
        q = Question.objects.get(source__original_filename="src2.docx")
        self.assertEqual((q.provenance, q.status), ("AI_DRAFT", Status.DRAFT))
        self.assertIn("AI draft", self.client_for(self.teacher).get(reverse("question_bank:list")).content.decode())
