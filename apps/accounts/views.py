from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from apps.audit.services import record

from .forms import EmailLoginForm, InstitutionRegistrationForm


class AppLoginView(LoginView):
    authentication_form = EmailLoginForm
    template_name = "accounts/login.html"
    redirect_authenticated_user = True


def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = InstitutionRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user, inst = form.save()
        login(request, user)
        request.session["active_institution_id"] = str(inst.id)
        record(user, "institution.registered", inst, institution=inst)
        messages.success(request, "Welcome! Your institution workspace is ready.")
        return redirect("institutions:settings")
    return render(request, "accounts/register.html", {"form": form})
