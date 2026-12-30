from django.http import HttpResponse, HttpResponseBadRequest, HttpResponsePermanentRedirect, HttpResponseRedirect
from django.shortcuts import render
from django.utils.cache import add_never_cache_headers

from .models import Redirecionamento
from .siteconfig import site_do_request


class LimitesEntradaPublicaMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        caminho = request.path_info
        if "\x00" in caminho:
            return HttpResponseBadRequest()
        if request.method == "POST" and not caminho.startswith(("/admin/", "/account/")):
            if caminho == "/submissoes/":
                limite = 26 * 1024 * 1024
            elif caminho.startswith("/submissoes/completar/"):
                limite = 12 * 1024 * 1024
            else:
                limite = 256 * 1024
            try:
                tamanho = int(request.META.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return HttpResponseBadRequest()
            if tamanho < 0:
                return HttpResponseBadRequest()
            if tamanho > limite:
                return HttpResponse("O envio excede o tamanho permitido.", status=413, content_type="text/plain; charset=utf-8")
        return self.get_response(request)


class SiteMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        caminho = request.path_info
        if caminho in {"/admin", "/account", "/static"} or caminho.startswith(("/admin/", "/account/", "/static/")):
            return self.get_response(request)

        publicacao = site_do_request(request)
        config = publicacao.configuracao
        if config and config.modo_manutencao and not (request.user.is_superuser and request.user.is_verified()):
            resposta = render(request, "editorial/manutencao.html", {"config": config}, status=503)
            resposta.headers["Retry-After"] = "3600"
            add_never_cache_headers(resposta)
            return resposta

        resposta = self.get_response(request)
        if resposta.status_code == 404 and request.method in {"GET", "HEAD"}:
            regra = Redirecionamento.objects.filter(origem=caminho).first()
            if regra:
                classe = HttpResponsePermanentRedirect if regra.permanente else HttpResponseRedirect
                return classe(regra.destino)
        return resposta
