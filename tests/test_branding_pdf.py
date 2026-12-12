import io
import unittest

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.branding import design as dz
from apps.exports import pdf_service, services as es
from apps.exports.models import PaperExport
from apps.exports.rendering import render_html
from apps.institutions.models import AssetKind, MediaAsset
from apps.papers import editor_services as eds, marking, services as ps
from apps.question_bank import richtext

from .base import PNG, ITGTestCase

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover
    PdfReader = None

try:
    pdf_service._chromium_binary()
    HAVE_CHROMIUM = bool(pdf_service._chromium_binary())
    try:
        import playwright  # noqa: F401
        HAVE_CHROMIUM = True
    except ImportError:
        pass
except Exception:  # pragma: no cover
    HAVE_CHROMIUM = False


def pdf_text(data):
    r = PdfReader(io.BytesIO(data))
    return len(r.pages), "\n".join(p.extract_text() for p in r.pages)


class DesignConfigTests(ITGTestCase):
    def test_normalize_clamps_and_rejects_bad_values(self):
        c = dz.normalize_design({"template": "NOPE", "logo_size_px": 9999, "accent": "red; background:url(x)", "header_align": "diagonal",
                                 "watermark": {"type": "text", "text": "x" * 500, "opacity": 5, "rotation": 500, "pages": "weird"},
                                 "footer": {"text": "y" * 999}})
        self.assertEqual(c["template"], "CLASSIC")
        self.assertEqual(c["logo_size_px"], 200)
        self.assertEqual(c["accent"], dz.preset_for("CLASSIC")["accent"])
        self.assertEqual(c["header_align"], "center")
        self.assertEqual((c["watermark"]["opacity"], c["watermark"]["rotation"], c["watermark"]["pages"]), (0.6, 90, "all"))
        self.assertLessEqual(len(c["watermark"]["text"]), 60)
        self.assertLessEqual(len(c["footer"]["text"]), 250)

    def test_three_templates_have_distinct_presets(self):
        cfgs = {k: dz.normalize_design({"template": k}) for k in dz.TEMPLATES}
        self.assertEqual(len({(c["header_align"], c["top_border"], c["logo_position"]) for c in cfgs.values()}), 3)

    def test_default_profiles_created_for_institution(self):
        from apps.branding.models import PaperDesignProfile
        self.assertEqual(set(PaperDesignProfile.objects.filter(institution=self.inst).values_list("template", flat=True)),
                         {"CLASSIC", "MODERN", "BOARD"})


class UploadTests(ITGTestCase):
    def test_logo_upload_validated_by_content(self):
        from django.core.exceptions import ValidationError
        from apps.institutions.services import store_image_asset
        ok = store_image_asset(institution=self.inst, uploaded_file=SimpleUploadedFile("x.png", PNG), kind=AssetKind.LOGO, user=self.owner)
        self.assertEqual(ok.content_type, "image/png")
        for name, data in (("evil.png", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"), ("a.png", b"not an image"),
                           ("shell.php", b"<?php echo 1;")):
            with self.assertRaises(ValidationError):
                store_image_asset(institution=self.inst, uploaded_file=SimpleUploadedFile(name, data), kind=AssetKind.LOGO)

    def test_upload_endpoint_and_institution_settings_logo(self):
        c = self.client_for(self.owner)
        r = c.post(reverse("branding:upload"), {"kind": "logo", "image": SimpleUploadedFile("l.png", PNG)})
        self.assertEqual(r.status_code, 200)
        asset = MediaAsset.objects.get(pk=r.json()["asset_id"])
        self.assertEqual(asset.institution, self.inst)
        bad = c.post(reverse("branding:upload"), {"kind": "logo", "image": SimpleUploadedFile("l.png", b"junk")})
        self.assertEqual(bad.status_code, 400)
        r = c.post(reverse("institutions:settings"), {"name": "Demo Academy Renamed", "tagline": "t", "address": "a", "phone": "1", "email": "a@b.co",
                                                      "website": "", "header_text": "Header!", "footer_text": "Footer!", "logo": SimpleUploadedFile("logo.png", PNG, "image/png")})
        self.assertEqual(r.status_code, 302, r.content.decode()[:600])
        from apps.branding.services import get_branding
        self.inst.refresh_from_db()
        b = get_branding(self.inst)
        self.assertEqual(self.inst.name, "Demo Academy Renamed")
        self.assertEqual((b.header_text, b.footer_text), ("Header!", "Footer!"))
        self.assertIsNotNone(b.logo)


class StudioAndRenderingTests(ITGTestCase):
    def setUp(self):
        self.paper = self.generate(seed=41)
        self.logo = MediaAsset.objects.get(pk=self.client_for(self.owner).post(
            reverse("branding:upload"), {"kind": "logo", "image": SimpleUploadedFile("l.png", PNG)}).json()["asset_id"])

    def studio_post(self, **over):
        data = {"template": "MODERN", "institution_name_override": "Override Academy", "tagline_override": "Learn well", "logo_asset_id": str(self.logo.pk),
                "logo_position": "BOTH", "logo_size_px": "80", "header_align": "center", "header_bg": "#eeeeee", "header_color": "#000000",
                "accent": "#aa0000", "top_border": "double", "header_spacing": "10", "header_text": "Examination Cell", "font_size": "12",
                "institution_name_size": "24", "show_institution_name": "on", "separator": "on", "show_exam_title": "on", "show_class": "on",
                "show_subject": "on", "show_date": "on", "show_total_marks": "on", "show_duration": "on", "show_student_name": "on", "show_roll_no": "on",
                "roll_style": "boxes", "roll_boxes": "9", "rh_enabled": "on", "rh_text": "Running Head", "f_contact": "on", "f_website": "on",
                "f_page_number": "on", "f_exam_code": "on", "f_text": "Best of luck", "f_confidentiality": "Strictly confidential",
                "wm_type": "text", "wm_text": "SAMPLE", "wm_opacity": "0.1", "wm_size": "60", "wm_rotation": "-30", "wm_position": "center",
                "wm_pages": "all", "action": "save"}
        data.update(over)
        return data

    def test_save_design_applies_to_paper_only(self):
        c = self.client_for(self.teacher)
        r = c.post(reverse("branding:paper", args=[self.paper.pk]), self.studio_post())
        self.assertEqual(r.status_code, 302)
        self.paper.refresh_from_db()
        self.assertEqual(self.paper.design["institution_name_override"], "Override Academy")
        self.assertEqual(self.paper.design["template"], "MODERN")
        self.inst.refresh_from_db()
        self.assertEqual(self.inst.name, "Demo Academy")          # permanent profile unchanged

    def test_live_preview_uses_same_template_as_export(self):
        c = self.client_for(self.teacher)
        r = c.post(reverse("branding:paper", args=[self.paper.pk]), self.studio_post(action="preview"))
        self.assertEqual(r.status_code, 200)
        page = r.content.decode()
        self.assertIn("srcdoc=", page)
        for frag in ("Override Academy", "Examination Cell", "SAMPLE", "data:image/png;base64", "Learn well"):
            self.assertIn(frag, page.replace("&quot;", '"').replace("&amp;", "&"))
        # the exact same renderer produces the export HTML
        self.client_for(self.teacher).post(reverse("branding:paper", args=[self.paper.pk]), self.studio_post())
        self.paper.refresh_from_db()
        html = render_html(self.paper, "question_paper")
        for frag in ("Override Academy", "Examination Cell", "data:image/png;base64", "class=\"wm\""):
            self.assertIn(frag, html)
        self.assertEqual(html.count("data:image/png;base64"), 2)       # BOTH logos

    def test_footer_header_and_watermark_settings_reach_html(self):
        c = self.client_for(self.teacher)
        c.post(reverse("branding:paper", args=[self.paper.pk]), self.studio_post(wm_pages="first", rh_text="Custom Running", f_text="Footer msg", wm_text="DRAFT COPY"))
        self.paper.refresh_from_db()
        html = render_html(self.paper, "question_paper")
        self.assertIn("position:absolute", html.split(".wm{")[1].split("}")[0])      # first page only
        self.assertIn("Custom Running", html)
        self.assertIn("Footer msg", html)
        self.assertIn("Strictly confidential", html)
        c.post(reverse("branding:paper", args=[self.paper.pk]), self.studio_post(wm_pages="all"))
        self.paper.refresh_from_db()
        self.assertIn("position:fixed", render_html(self.paper, "question_paper").split(".wm{")[1].split("}")[0])

    def test_image_watermark_and_banner(self):
        wm = MediaAsset.objects.get(pk=self.client_for(self.owner).post(
            reverse("branding:upload"), {"kind": "watermark", "image": SimpleUploadedFile("w.png", PNG)}).json()["asset_id"])
        self.client_for(self.teacher).post(reverse("branding:paper", args=[self.paper.pk]),
                                           self.studio_post(wm_type="image", wm_asset_id=str(wm.pk), banner_asset_id=str(wm.pk)))
        self.paper.refresh_from_db()
        html = render_html(self.paper, "question_paper")
        self.assertIn('<div class="wm"><img src="data:image/png', html)
        self.assertIn('class="banner"', html)

    def test_css_injection_via_text_fields_is_escaped(self):
        self.client_for(self.teacher).post(reverse("branding:paper", args=[self.paper.pk]),
                                           self.studio_post(f_text='"; } </style><script>alert(1)</script>', rh_text='</style><b>x'))
        self.paper.refresh_from_db()
        html = render_html(self.paper, "question_paper")
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertEqual(html.lower().count("</style>"), 1)

    def test_cannot_use_foreign_asset_in_studio(self):
        foreign = MediaAsset.objects.get(pk=self.client_for(self.other_owner).post(
            reverse("branding:upload"), {"kind": "logo", "image": SimpleUploadedFile("l.png", PNG)}).json()["asset_id"])
        self.client_for(self.teacher).post(reverse("branding:paper", args=[self.paper.pk]), self.studio_post(logo_asset_id=str(foreign.pk)))
        self.paper.refresh_from_db()
        self.assertNotEqual(self.paper.design.get("logo_asset_id"), str(foreign.pk))

    def test_finalized_design_is_frozen(self):
        ps.finalize(self.paper, self.teacher)
        r = self.client_for(self.teacher).post(reverse("branding:paper", args=[self.paper.pk]), self.studio_post())
        self.assertEqual(r.status_code, 403)

    def test_profile_studio_and_default(self):
        from apps.branding.models import PaperDesignProfile
        prof = PaperDesignProfile.objects.get(institution=self.inst, template="BOARD")
        c = self.client_for(self.teacher)
        self.assertEqual(c.get(reverse("branding:profile", args=[prof.pk])).status_code, 200)
        r = c.post(reverse("branding:profile", args=[prof.pk]), self.studio_post(template="BOARD", logo_asset_id=""))
        self.assertEqual(r.status_code, 302)
        prof.refresh_from_db()
        self.assertEqual(prof.config["header_text"], "Examination Cell")
        c.post(reverse("branding:default", args=[prof.pk]))
        self.assertEqual(self.generate(seed=42).design["template"], "BOARD")


class DocumentContentTests(ITGTestCase):
    def setUp(self):
        self.paper = self.generate(seed=51)
        self.paper.meta = {"exam_date": "15 March 2027", "academic_year": "2026-27", "exam_code": "ENG9-T1"}
        self.paper.save()
        ps.finalize(self.paper, self.teacher)
        self.paper.refresh_from_db()

    def test_student_paper_has_no_answers(self):
        html = render_html(self.paper, "question_paper")
        d = ps.serialize(self.paper)
        checked = 0
        for s in d["sections"]:
            for q in s["questions"]:
                snap = q["snapshot"]
                if snap.get("answer"):
                    ans = richtext.plain_text(snap["answer"])
                    if len(ans) > 15:
                        self.assertNotIn(ans, html)
                        checked += 1
                if snap.get("explanation"):
                    self.assertNotIn(richtext.plain_text(snap["explanation"]), html)
        self.assertGreater(checked, 5)
        self.assertNotIn("CONFIDENTIAL", html)
        self.assertNotIn("Answer Key", html)

    def test_numbering_and_marks_in_student_paper(self):
        html = render_html(self.paper, "question_paper")
        total = marking.paper_totals(ps.serialize(self.paper))["question_count"]
        for n in (1, total):
            self.assertIn(f"Q{n}.", html)
        self.assertNotIn(f"Q{total + 1}.", html)
        self.assertIn("Attempt any 5 of 8 questions.", html)
        self.assertIn("Attempt any 2 of 4 questions.", html)
        self.assertIn("Total: 50 Marks", html)
        self.assertIn("[10 Marks]", html)
        self.assertIn("[1 Mark]", html)
        self.assertIn("15 March 2027", html)

    def test_answer_key_matches_options_and_marks(self):
        html = render_html(self.paper, "answer_key")
        self.assertIn("CONFIDENTIAL", html)
        d = ps.serialize(self.paper)
        mcq = next(q for q in d["sections"][0]["questions"])
        letter = chr(65 + next(i for i, o in enumerate(mcq["snapshot"]["options"]) if o["is_correct"]))
        self.assertIn(f'<span class="ok">({letter})</span>', html)
        self.assertIn("(a)", html)      # comprehension sub-answers

    def test_marking_scheme_has_rubric_and_part_breakdown(self):
        html = render_html(self.paper, "marking_scheme")
        self.assertIn("Marking breakdown", html)
        for s in ps.serialize(self.paper)["sections"]:
            for q in s["questions"]:
                if q["snapshot"]["marking_style"] == "RUBRIC":
                    self.assertIn("Content and relevance", html)
                    return

    def test_assessment_sheet_totals(self):
        html = render_html(self.paper, "assessment_sheet")
        self.assertIn("Total obtained", html)
        self.assertIn("/ 50", html)
        self.assertIn("Checked by", html)
        self.assertIn("Marks awarded", html)
        self.assertNotIn("Expected answer", html)

    def test_export_requires_finalization(self):
        draft = self.generate(seed=52)
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            es.export_paper(draft, "question_paper", self.teacher)

    def test_html_preview_endpoint_and_reviewer_rights(self):
        url = reverse("exports:html", args=[self.paper.pk, "answer_key"])
        self.assertEqual(self.client_for(self.teacher).get(url).status_code, 200)
        self.assertEqual(self.client_for(self.other_owner).get(url).status_code, 404)
        self.assertEqual(self.client_for(self.teacher).get(reverse("exports:html", args=[self.paper.pk, "bogus"])).status_code, 404)

    @unittest.skipUnless(HAVE_CHROMIUM and PdfReader, "needs a Chromium binary/Playwright and pypdf")
    def test_pdf_generation_content_and_pagination(self):
        exports = {k: es.export_paper(self.paper, k, self.teacher) for k in ("question_paper", "answer_key", "marking_scheme", "assessment_sheet")}
        self.assertEqual(PaperExport.objects.filter(paper=self.paper).count(), 4)
        pages, text = pdf_text(exports["question_paper"].file.read())
        self.assertGreaterEqual(pages, 2)                                       # multi-page layout
        self.assertIn("Section A", text)
        self.assertIn("Q1.", text)
        self.assertIn(f"Page 1 of {pages}", text)                               # page numbering
        self.assertIn(f"Page {pages} of {pages}", text)
        self.assertIn("ENG9-T1", text)                                          # exam code in footer
        total = marking.paper_totals(ps.serialize(self.paper))["question_count"]
        self.assertIn(f"Q{total}.", text)                                       # no missing text at the end
        self.assertIn("Total: 50 Marks", text)
        self.assertEqual(text.count("Demo Academy —"), pages - 1)               # running header: not on page 1
        _, key = pdf_text(exports["answer_key"].file.read())
        self.assertIn("ANSWER KEY", key)
        _, scheme = pdf_text(exports["marking_scheme"].file.read())
        self.assertIn("Marking breakdown", scheme)
        spages, sheet = pdf_text(exports["assessment_sheet"].file.read())
        self.assertIn("Teacher remarks", sheet)
        self.assertNotIn("ANSWER KEY", text)
        for e in exports.values():
            self.assertEqual(e.file.open("rb").read()[:5], b"%PDF-")
            self.assertEqual(e.paper_content_hash, self.paper.content_hash)

    @unittest.skipUnless(HAVE_CHROMIUM and PdfReader, "needs a Chromium binary/Playwright and pypdf")
    def test_pdf_download_flow_and_history(self):
        c = self.client_for(self.teacher)
        r = c.post(reverse("exports:generate", args=[self.paper.pk]), {"kind": "all"})
        self.assertEqual(r.status_code, 302)
        exps = list(PaperExport.objects.filter(paper=self.paper))
        self.assertEqual(len(exps), 4)
        r = c.get(reverse("exports:download", args=[exps[0].pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertIn(exps[0].kind, c.get(reverse("exports:list", args=[self.paper.pk])).content.decode())

    @unittest.skipUnless(HAVE_CHROMIUM and PdfReader, "needs a Chromium binary/Playwright and pypdf")
    def test_watermark_and_logo_do_not_break_pdf_text(self):
        d = dict(self.paper.design)
        d["watermark"] = dict(d["watermark"], type="text", text="SAMPLE", opacity=0.1)
        d["footer"] = dict(d["footer"], confidentiality="Confidential")
        draft = self.generate(seed=53)
        draft.design = d
        draft.save()
        ps.finalize(draft, self.teacher)
        draft.refresh_from_db()
        _, text = pdf_text(es.export_paper(draft, "question_paper", self.teacher).file.read())
        self.assertIn("SAMPLE", "".join(text.split()))      # rotated text extracts in fragments
        self.assertIn("Confidential".replace("fi", "ﬁ"), text)
        self.assertIn("Q1.", text)
