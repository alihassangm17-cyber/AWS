from django import forms
from django.contrib.auth import get_user_model, password_validation

from .models import Institution, Role

User = get_user_model()


class InstitutionProfileForm(forms.ModelForm):
    logo = forms.FileField(required=False, help_text="PNG, JPEG, GIF or WebP (checked by content).")
    header_text = forms.CharField(max_length=250, required=False)
    footer_text = forms.CharField(max_length=250, required=False)

    class Meta:
        model = Institution
        fields = ["name", "tagline", "address", "phone", "email", "website"]
        widgets = {"address": forms.Textarea(attrs={"rows": 3})}


class AddMemberForm(forms.Form):
    email = forms.EmailField()
    full_name = forms.CharField(max_length=150, required=False)
    role = forms.ChoiceField(choices=Role.choices)
    password = forms.CharField(widget=forms.PasswordInput, required=False,
                               help_text="Required only when creating a new account.")

    def __init__(self, *args, can_assign_owner=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_assign_owner:
            self.fields["role"].choices = [c for c in Role.choices if c[0] != Role.OWNER]

    def clean(self):
        data = super().clean()
        email = (data.get("email") or "").lower()
        self.existing_user = User.objects.filter(email=email).first()
        if not self.existing_user:
            pw = data.get("password")
            if not pw:
                self.add_error("password", "A password is required for a new account.")
            else:
                try:
                    password_validation.validate_password(pw)
                except forms.ValidationError as exc:
                    self.add_error("password", exc)
        return data
