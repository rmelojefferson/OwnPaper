"""Settings for the standalone OwnPaper Django application."""

import os
from ipaddress import ip_network
from urllib.parse import urlsplit
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import validate_email

BASE_DIR = Path(__file__).resolve().parents[2]


def flag(name, default=False):
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


def values(name, default=""):
    return [part.strip() for part in os.getenv(name, default).split(",") if part.strip()]


DEBUG = flag("OWNPAPER_NATIVE_DEBUG")
SECRET_KEY = os.getenv("OWNPAPER_NATIVE_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Defina OWNPAPER_NATIVE_SECRET_KEY.")
    SECRET_KEY = "django-insecure-ownpaper-native-local-development-only"

ALLOWED_HOSTS = values("OWNPAPER_NATIVE_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = values("OWNPAPER_NATIVE_CSRF_TRUSTED_ORIGINS")
OWNPAPER_SITE_NAME = os.getenv("OWNPAPER_SITE_NAME", "OwnPaper")
PUBLIC_BASE_URL = os.getenv("OWNPAPER_NATIVE_PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
public_url = urlsplit(PUBLIC_BASE_URL)
if public_url.scheme not in {"http", "https"} or not public_url.hostname or any((
    public_url.path, public_url.query, public_url.fragment, public_url.username, public_url.password,
)):
    raise ImproperlyConfigured("OWNPAPER_NATIVE_PUBLIC_BASE_URL deve ser a origem HTTP ou HTTPS da instalação.")
OWNPAPER_PANEL_TERMS_VERSION = os.getenv("OWNPAPER_PANEL_TERMS_VERSION", "2026-06-02")
OWNPAPER_PANEL_TERMS_REQUIRED = flag("OWNPAPER_PANEL_TERMS_REQUIRED", True)

INSTALLED_APPS = [
    "editorial",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "django_otp",
    "django_otp.plugins.otp_static",
    "django_otp.plugins.otp_totp",
    "two_factor",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "editorial.middleware.LimitesEntradaPublicaMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "editorial.middleware.SiteMiddleware",
    "editorial.privacidade.MetricasMiddleware",
    "config.middleware_security_headers.OwnPaperSecurityHeadersMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls_native"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "editorial.context_processors.identidade",
            ],
        },
    },
]

if flag("OWNPAPER_NATIVE_SQLITE"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.getenv("OWNPAPER_NATIVE_DB_NAME", str(BASE_DIR / "native.sqlite3")),
        },
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("OWNPAPER_NATIVE_DB_NAME", "ownpaper_native"),
            "USER": os.getenv("OWNPAPER_NATIVE_DB_USER", "ownpaper_native"),
            "PASSWORD": os.getenv("OWNPAPER_NATIVE_DB_PASSWORD", ""),
            "HOST": os.getenv("OWNPAPER_NATIVE_DB_HOST", "127.0.0.1"),
            "PORT": os.getenv("OWNPAPER_NATIVE_DB_PORT", "5432"),
        },
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "config.password_validators.StrongPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = os.getenv("DJANGO_TIME_ZONE", "UTC")
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "static" / "native"
STATICFILES_DIRS = [BASE_DIR / "config" / "static"]
EDITOR_BUNDLE_DIR = BASE_DIR / "static" / "native-bundle"
EDITOR_DISPONIVEL = (EDITOR_BUNDLE_DIR / "editorial" / "editor.js").is_file()
if EDITOR_DISPONIVEL:
    STATICFILES_DIRS.append(EDITOR_BUNDLE_DIR)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}

LOGIN_URL = "two_factor:login"
LOGIN_REDIRECT_URL = "/admin/"
LOGOUT_REDIRECT_URL = "/account/login/"
OTP_TOTP_ISSUER = OWNPAPER_SITE_NAME
TWO_FACTOR_PATCH_ADMIN = False
TWO_FACTOR_QR_FACTORY = "qrcode.image.svg.SvgPathImage"

EMAIL_BACKEND = os.getenv(
    "DJANGO_EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = os.getenv("DJANGO_EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("DJANGO_EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("DJANGO_EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("DJANGO_EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = flag("DJANGO_EMAIL_USE_TLS", True)
EMAIL_USE_SSL = flag("DJANGO_EMAIL_USE_SSL")
if EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend" and EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("Use apenas um modo de criptografia no SMTP: SSL ou STARTTLS.")
DEFAULT_FROM_EMAIL = os.getenv("DJANGO_DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "no-reply@localhost")

SESSION_COOKIE_NAME = "ownpaper_native_sessionid"
CSRF_COOKIE_NAME = "ownpaper_native_csrftoken"
SESSION_COOKIE_SECURE = flag("OWNPAPER_NATIVE_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SECURE_SSL_REDIRECT = flag("OWNPAPER_NATIVE_SSL_REDIRECT", not DEBUG)
SECURE_HSTS_SECONDS = int(os.getenv(
    "OWNPAPER_NATIVE_HSTS_SECONDS", "86400" if public_url.scheme == "https" and not DEBUG else "0",
))
if flag("OWNPAPER_NATIVE_TRUST_HTTPS_PROXY"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

OWNPAPER_INDEXADOR_SLUG = os.getenv("OWNPAPER_INDEXADOR_SLUG", "indexador")
OWNPAPER_CLAMAV_ENABLED = flag("OWNPAPER_CLAMAV_ENABLED")
OWNPAPER_CLAMAV_HOST = os.getenv("OWNPAPER_CLAMAV_HOST", "clamav")
OWNPAPER_CLAMAV_PORT = int(os.getenv("OWNPAPER_CLAMAV_PORT", "3310"))
OWNPAPER_CLAMAV_TIMEOUT = int(os.getenv("OWNPAPER_CLAMAV_TIMEOUT", "30"))

OWNPAPER_NATIVE_MEDIA_ROOT = Path(
    os.getenv("OWNPAPER_NATIVE_MEDIA_ROOT", str(BASE_DIR / "private_media" / "native")),
)
OWNPAPER_VIDEO_MAX_MB = max(1, int(os.getenv("OWNPAPER_VIDEO_MAX_MB", "500")))

OWNPAPER_NATIVE_PROXIES = tuple(
    ip_network(rede) for rede in values("OWNPAPER_NATIVE_PROXIES")
)
OWNPAPER_CONTATO_ATIVO = flag("OWNPAPER_CONTATO_ATIVO", True)
EMAIL_TIMEOUT = int(os.getenv("DJANGO_EMAIL_TIMEOUT", "15"))
OWNPAPER_NEWSLETTER_ATIVA = flag("OWNPAPER_NEWSLETTER_ATIVA", True)
OWNPAPER_COMENTARIOS_ATIVOS = flag("OWNPAPER_COMENTARIOS_ATIVOS", True)
OWNPAPER_SUBMISSOES_ATIVAS = flag("OWNPAPER_SUBMISSOES_ATIVAS")
OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO = flag("OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO")
OWNPAPER_QUIZ_ATIVO = flag("OWNPAPER_QUIZ_ATIVO", True)
OWNPAPER_QUIZ_REQUER_LOGIN = flag("OWNPAPER_QUIZ_REQUER_LOGIN")
OWNPAPER_TURNSTILE_SITE_KEY = os.getenv("OWNPAPER_TURNSTILE_SITE_KEY", "").strip()
OWNPAPER_TURNSTILE_SECRET_KEY = os.getenv("OWNPAPER_TURNSTILE_SECRET_KEY", "").strip()
if bool(OWNPAPER_TURNSTILE_SITE_KEY) != bool(OWNPAPER_TURNSTILE_SECRET_KEY):
    raise ImproperlyConfigured("Configure a chave do site e a chave secreta do Turnstile juntas.")
OWNPAPER_OAUTH_LEITOR = {
    provedor.lower(): (os.getenv(f"OWNPAPER_OAUTH_{provedor}_CLIENT_ID", "").strip(),
                      os.getenv(f"OWNPAPER_OAUTH_{provedor}_CLIENT_SECRET", "").strip())
    for provedor in ("GOOGLE", "ORCID")
}

OWNPAPER_NATIVE_BACKUP_ROOT = Path(os.getenv("OWNPAPER_NATIVE_BACKUP_ROOT", str(BASE_DIR / "backups" / "native")))
OWNPAPER_BACKUP_AGENDADO = flag("OWNPAPER_BACKUP_AGENDADO")
OWNPAPER_BACKUP_RETENCAO_DIAS = max(1, int(os.getenv("OWNPAPER_BACKUP_RETENCAO_DIAS", "30")))
OWNPAPER_BACKUP_WEBDAV_URL = os.getenv("OWNPAPER_BACKUP_WEBDAV_URL", "").strip().rstrip("/")
OWNPAPER_BACKUP_WEBDAV_USER = os.getenv("OWNPAPER_BACKUP_WEBDAV_USER", "")
OWNPAPER_BACKUP_WEBDAV_PASSWORD = os.getenv("OWNPAPER_BACKUP_WEBDAV_PASSWORD", "")

SERIALIZATION_MODULES = {"ownpaper_json": "config.serializacao"}

OWNPAPER_ANALYTICS_ATIVO = flag("OWNPAPER_ANALYTICS_ATIVO", True)
OWNPAPER_ANALYTICS_RETENCAO_DIAS = max(1, int(os.getenv("OWNPAPER_ANALYTICS_RETENCAO_DIAS", "90")))
OWNPAPER_PRIVACIDADE_PRAZO_DIAS = max(1, int(os.getenv("OWNPAPER_PRIVACIDADE_PRAZO_DIAS", "3")))
OWNPAPER_PRIVACIDADE_CONTROLADOR = os.getenv("OWNPAPER_PRIVACIDADE_CONTROLADOR", "").strip()
OWNPAPER_PRIVACIDADE_CONTATO = os.getenv("OWNPAPER_PRIVACIDADE_CONTATO", "").strip()
if OWNPAPER_PRIVACIDADE_CONTATO:
    try:
        validate_email(OWNPAPER_PRIVACIDADE_CONTATO)
    except ValidationError:
        raise ImproperlyConfigured("OWNPAPER_PRIVACIDADE_CONTATO deve conter um endereço de e-mail.") from None

OWNPAPER_SEO_OLLAMA_URL = os.getenv("OWNPAPER_SEO_OLLAMA_URL", "").strip().rstrip("/")
OWNPAPER_SEO_OLLAMA_MODELO = os.getenv("OWNPAPER_SEO_OLLAMA_MODELO", "qwen2.5:0.5b")
