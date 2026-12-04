import csv

from django.http import StreamingHttpResponse


def celula_segura(valor):
    # Protege valores armazenados e importados ao abri-los em planilhas.
    if isinstance(valor, str) and valor.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + valor
    return valor


class LinhaCSV:
    def write(self, texto):
        return texto


def resposta_csv(nome, colunas, linhas):
    writer = csv.writer(LinhaCSV())

    def conteudo():
        yield writer.writerow(colunas)
        for linha in linhas:
            yield writer.writerow(celula_segura(valor) for valor in linha)

    resposta = StreamingHttpResponse(conteudo(), content_type="text/csv; charset=utf-8")
    resposta.headers["Content-Disposition"] = f'attachment; filename="{nome}"'
    return resposta
