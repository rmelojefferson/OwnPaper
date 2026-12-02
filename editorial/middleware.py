from django.http import HttpResponsePermanentRedirect, HttpResponseRedirect
from django.shortcuts import render
from django.utils.cache import add_never_cache_headers

from .models import Redirecionamento
from .siteconfig import site_do_request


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
