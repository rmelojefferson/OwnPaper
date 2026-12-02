from django.contrib.auth import views as auth_views
from django.urls import include, path

from editorial.contas import PrimeiroAcessoView, RecuperarSenhaView
from editorial.seguranca import rotas_two_factor

urlpatterns = [
    path("", include(rotas_two_factor)),
    path(
        "account/password-reset/primeiro-acesso/<uidb64>/<token>/",
        PrimeiroAcessoView.as_view(), name="primeiro_acesso",
    ),
    path(
        "account/password-reset/",
        RecuperarSenhaView.as_view(), name="password_reset",
    ),
    path(
        "account/password-reset/enviado/",
        auth_views.PasswordResetDoneView.as_view(template_name="editorial/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "account/password-reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(template_name="editorial/password_reset_confirm.html"),
        name="password_reset_confirm",
    ),
    path(
        "account/password-reset/completo/",
        auth_views.PasswordResetCompleteView.as_view(template_name="editorial/password_reset_complete.html"),
        name="password_reset_complete",
    ),
    path("", include("editorial.urls")),
]
