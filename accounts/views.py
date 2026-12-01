from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render
from django.urls import reverse

from .emails import send_welcome
from .forms import SignupForm


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        send_welcome(user, form.cleaned_data["password"])
        login(request, user)
        return redirect("dashboard")
    return render(request, "accounts/signup.html", {"form": form})


class StudentLoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def get_success_url(self):          # strictly the student dashboard
        return reverse("dashboard")
