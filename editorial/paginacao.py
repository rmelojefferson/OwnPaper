from django.core.paginator import Paginator


def pagina_de(request, items, *, tamanho=25):
    return Paginator(items, tamanho).get_page(request.GET.get("page"))
