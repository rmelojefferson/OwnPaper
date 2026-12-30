from .models import Autor, Coautoria, Submissao


ESTADOS_DA_FICHA = (Submissao.Estado.ACEITA, Submissao.Estado.CONVERTIDA)
ESTADOS_DO_CONVITE = (Submissao.Estado.RECEBIDA, Submissao.Estado.TRIAGEM, Submissao.Estado.AJUSTES, Submissao.Estado.ACEITA)


def autor_da_submissao(proposta):
    return autor_do_leitor(proposta.leitor, nome_exibicao=proposta.nome_publico, mini_bio=proposta.mini_bio, orcid=proposta.orcid)


def autor_do_leitor(leitor, *, nome_exibicao="", mini_bio="", orcid=""):
    usuario = leitor.usuario if leitor.usuario_id and leitor.usuario.is_staff else None
    if usuario:
        autor = Autor.objects.select_for_update().filter(usuario=usuario).first()
        if autor and not autor.leitor_id and not Autor.objects.filter(leitor=leitor).exists():
            autor.leitor = leitor
            autor.orcid = autor.orcid or orcid
            autor.save(update_fields=["leitor", "orcid"])
            return autor
    autor, criado = Autor.objects.select_for_update().get_or_create(
        leitor=leitor,
        defaults={
            "slug": f"convidado-{leitor.pk}",
            "nome_completo": leitor.nome,
            "nome_exibicao": nome_exibicao,
            "mini_bio": mini_bio,
            "orcid": orcid,
        },
    )
    if usuario and not autor.usuario_id and not Autor.objects.filter(usuario=usuario).exists():
        autor.usuario = usuario
        autor.save(update_fields=["usuario"])
    if not criado and not autor.orcid and orcid:
        autor.orcid = orcid
        autor.save(update_fields=["orcid"])
    return autor


def token_ficha_autoria(leitor):
    if leitor is None or not Autor.objects.filter(leitor=leitor, ficha_liberada=True).exists():
        return None
    propria = Submissao.objects.filter(leitor=leitor, estado__in=ESTADOS_DA_FICHA).values_list("token", flat=True).first()
    if propria:
        return propria
    return leitor.convites_autoria.filter(
        estado=Coautoria.Estado.CONFIRMADA, submissao__estado__in=ESTADOS_DA_FICHA,
    ).values_list("submissao__token", flat=True).first()


def submissao_com_orcid(publicacao):
    proposta = getattr(publicacao, "submissao", None)
    if proposta and proposta.orcid_publicacao_obrigatorio and proposta.leitor_id:
        return proposta
    return None


def creditos_autoria(publicacao, versao):
    proposta = getattr(publicacao, "submissao", None)
    obrigatorios = {}
    if proposta and proposta.orcid_publicacao_obrigatorio and proposta.leitor_id:
        obrigatorios[proposta.leitor_id] = proposta.orcid
    if proposta and proposta.orcid_coautores_obrigatorio:
        obrigatorios.update(proposta.coautorias.filter(
            estado=Coautoria.Estado.CONFIRMADA, leitor__isnull=False,
        ).exclude(orcid="").values_list("leitor_id", "orcid"))
    return [
        {"autor": autor, "orcid": obrigatorios.get(autor.leitor_id) or autor.orcid_publico}
        for autor in versao.assinaturas
    ]
