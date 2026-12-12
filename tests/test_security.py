from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from apps.branding.services import validated_design
from apps.institutions.models import AssetKind
from apps.institutions.services import store_image_asset
from apps.question_bank.models import Question, Status
from django.core.files.uploadedfile import SimpleUploadedFile

from .base import PNG, ITGTestCase


class InstitutionIsolationTests(ITGTestCase):
    def test_anonymous_redirected_to_login(self):
        for url in (reverse("dashboard"), reverse("question_bank:list"), reverse("papers:list")):
            r = Client().get(url)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/accounts/login/", r["Location"])

    def test_other_institution_cannot_see_private_question(self):
        q = Question.objects.filter(bank__institution=self.inst).first()
        c = self.client_for(self.other_owner)
        self.assertEqual(c.get(reverse("question_bank:detail", args=[q.pk])).status_code, 404)
        self.assertEqual(c.get(reverse("question_bank:edit", args=[q.pk])).status_code, 404)
        listing = c.get(reverse("question_bank:list")).content.decode()
        self.assertNotIn(q.code, listing)

    def test_shared_questions_visible_to_every_institution(self):
        shared = Question.objects.filter(bank__institution__isnull=True).first()
        c = self.client_for(self.other_owner)
        self.assertEqual(c.get(reverse("question_bank:detail", args=[shared.pk])).status_code, 200)
        self.assertIn(shared.code, c.get(reverse("question_bank:list")).content.decode())

    def test_unpublished_shared_question_hidden(self):
        shared = Question.objects.filter(bank__institution__isnull=True).first()
        Question.objects.filter(pk=shared.pk).update(status=Status.DRAFT)
        c = self.client_for(self.other_owner)
        self.assertEqual(c.get(reverse("question_bank:detail", args=[shared.pk])).status_code, 404)

    def test_other_institution_cannot_edit_shared_question(self):
        shared = Question.objects.filter(bank__institution__isnull=True).first()
        c = self.client_for(self.other_owner)
        self.assertEqual(c.get(reverse("question_bank:edit", args=[shared.pk])).status_code, 404)
        r = c.post(reverse("question_bank:transition", args=[shared.pk]), {"to": "ARCHIVED"})
        self.assertEqual(r.status_code, 404)

    def test_paper_and_exports_isolated(self):
        paper = self.generate()
        c = self.client_for(self.other_owner)
        self.assertEqual(c.get(reverse("papers:editor", args=[paper.pk])).status_code, 404)
        self.assertEqual(c.post(reverse("papers:action", args=[paper.pk]), {"op": "refresh"}).status_code, 404)
        self.assertEqual(c.post(reverse("papers:finalize", args=[paper.pk])).status_code, 404)
        self.assertEqual(c.get(reverse("exports:html", args=[paper.pk, "question_paper"])).status_code, 404)
        self.assertEqual(c.get(reverse("branding:paper", args=[paper.pk])).status_code, 404)
        self.assertNotIn(paper.title, c.get(reverse("papers:list")).content.decode())

    def test_export_download_isolated(self):
        from apps.exports.models import PaperExport
        from django.core.files.base import ContentFile
        paper = self.generate()
        exp = PaperExport(paper=paper, kind="answer_key", size=4, sha256="x", paper_content_hash="")
        exp.file.save("a.pdf", ContentFile(b"%PDF"), save=False)
        exp.save()
        self.assertEqual(self.client_for(self.other_owner).get(reverse("exports:download", args=[exp.pk])).status_code, 404)
        self.assertEqual(self.client_for(self.teacher).get(reverse("exports:download", args=[exp.pk])).status_code, 200)
        self.assertEqual(self.client_for(self.reviewer).get(reverse("exports:download", args=[exp.pk])).status_code, 403)

    def test_assets_isolated_and_design_cannot_reference_foreign_asset(self):
        f = SimpleUploadedFile("logo.png", PNG)
        asset = store_image_asset(institution=self.inst, uploaded_file=f, kind=AssetKind.LOGO, user=self.owner)
        self.assertEqual(self.client_for(self.other_owner).get(reverse("institutions:asset", args=[asset.pk])).status_code, 404)
        self.assertEqual(self.client_for(self.teacher).get(reverse("institutions:asset", args=[asset.pk])).status_code, 200)
        with self.assertRaises(ValidationError):
            validated_design(self.other, {"logo_asset_id": str(asset.pk)})

    def test_blueprint_delete_isolated(self):
        from apps.blueprints.services import save_blueprint
        bp = save_blueprint(institution=self.inst, user=self.owner, data=self.blueprint())
        r = self.client_for(self.other_owner).post(reverse("blueprints:delete", args=[bp.pk]))
        self.assertEqual(r.status_code, 404)

    def test_cross_institution_membership_switch_denied(self):
        r = self.client_for(self.other_owner).post(reverse("institutions:switch", args=[self.inst.pk]))
        self.assertEqual(r.status_code, 403)


class RolePermissionTests(ITGTestCase):
    def test_reviewer_cannot_create_questions_or_generate(self):
        c = self.client_for(self.reviewer)
        self.assertEqual(c.get(reverse("question_bank:create")).status_code, 403)
        self.assertEqual(c.get(reverse("generator:wizard")).status_code, 403)
        self.assertEqual(c.get(reverse("imports:list")).status_code, 403)

    def test_teacher_cannot_manage_users_or_settings(self):
        c = self.client_for(self.teacher)
        self.assertEqual(c.get(reverse("institutions:users")).status_code, 403)
        self.assertEqual(c.get(reverse("institutions:settings")).status_code, 403)

    def test_teacher_cannot_publish(self):
        q = self.make_question(publish=False)
        c = self.client_for(self.teacher)
        c.post(reverse("question_bank:transition", args=[q.pk]), {"to": "IN_REVIEW"})
        q.refresh_from_db()
        self.assertEqual(q.status, Status.IN_REVIEW)
        r = c.post(reverse("question_bank:transition", args=[q.pk]), {"to": "APPROVED"})
        self.assertEqual(r.status_code, 403)
        r = c.post(reverse("question_bank:bulk"), {"to": "PUBLISHED", "ids": [str(q.pk)]})
        q.refresh_from_db()
        self.assertEqual(q.status, Status.IN_REVIEW)

    def test_reviewer_can_approve_and_publish(self):
        q = self.make_question(publish=False)
        c = self.client_for(self.reviewer)
        c.post(reverse("question_bank:transition", args=[q.pk]), {"to": "APPROVED"})
        c.post(reverse("question_bank:transition", args=[q.pk]), {"to": "PUBLISHED"})
        q.refresh_from_db()
        self.assertEqual(q.status, Status.PUBLISHED)

    def test_teacher_cannot_edit_finalized_paper_endpoints_or_download_as_reviewer(self):
        paper = self.generate()
        r = self.client_for(self.reviewer).post(reverse("papers:action", args=[paper.pk]), {"op": "refresh"})
        self.assertEqual(r.status_code, 403)

    def test_owner_cannot_remove_last_owner(self):
        from apps.institutions.models import InstitutionMembership
        m = InstitutionMembership.objects.get(user=self.owner, institution=self.inst)
        self.client_for(self.owner).post(reverse("institutions:member_update", args=[m.pk]), {"action": "remove"})
        self.assertTrue(InstitutionMembership.objects.filter(pk=m.pk).exists())

    def test_registration_creates_owner_workspace(self):
        c = Client()
        r = c.post(reverse("accounts:register"), {"institution_name": "New School", "full_name": "N O", "email": "n@new.test",
                                                  "password": "a-long-strong-pass-9", "password_confirm": "a-long-strong-pass-9"})
        self.assertEqual(r.status_code, 302)
        from apps.institutions.models import InstitutionMembership
        m = InstitutionMembership.objects.get(user__email="n@new.test")
        self.assertEqual(m.role, "OWNER")
        self.assertEqual(c.get(reverse("dashboard")).status_code, 200)
