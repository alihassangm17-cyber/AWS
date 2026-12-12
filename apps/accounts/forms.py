from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.db import transaction
from django.utils.text import slugify

User = get_user_model()


class EmailLoginForm(AuthenticationForm):
    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autofocus": True}))


class InstitutionRegistrationForm(forms.Form):
    """An institution administrator registers and creates the institution."""

    institution_name = forms.CharField(max_length=200)
    full_name = forms.CharField(max_length=150)
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput)
    password_confirm = forms.CharField(widget=forms.PasswordInput, label="Confirm password")

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean(self):
        data = super().clean()
        if data.get("password") and data.get("password") != data.get("password_confirm"):
            self.add_error("password_confirm", "Passwords do not match.")
        if data.get("password"):
            try:
                password_validation.validate_password(data["password"])
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        return data

    @transaction.atomic
    def save(self):
        from apps.institutions.models import Institution, InstitutionMembership, Role
        from apps.institutions.services import unique_slug

        d = self.cleaned_data
        user = User.objects.create_user(d["email"], d["password"], full_name=d["full_name"])
        inst = Institution.objects.create(
            name=d["institution_name"], slug=unique_slug(Institution, slugify(d["institution_name"]) or "institution")
        )
        InstitutionMembership.objects.create(user=user, institution=inst, role=Role.OWNER)
        return user, inst
