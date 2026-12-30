# Privacidade e estatísticas

A página `/cookies/` descreve os cookies, o uso de sessão e as preferências. O aviso aparece sobre a página pública. O visitante pode escolher cookies essenciais ou consentir com a coleta opcional e pode voltar às preferências.

Cookies essenciais dão suporte à sessão, segurança e conta de leitor. As métricas internas nativas dependem do consentimento e da configuração `OWNPAPER_ANALYTICS_ATIVO`. A retenção pode ser ajustada em `OWNPAPER_ANALYTICS_RETENCAO_DIAS`. A rotina de limpeza também remove registros temporários conforme o fluxo.

A rota `/privacidade/dados/` recebe solicitações de dados e usa confirmação por e-mail. O link inicial é válido por 48 horas. A exportação gera um arquivo JSON após a confirmação. A exclusão é agendada para três dias após a confirmação por padrão. Nesse intervalo, o titular pode usar o link de cancelamento enviado por e-mail.

A rotina de exclusão desativa e anonimiza a conta de leitor. Preserva comentários, avaliações, publicações e propostas, atualiza a atribuição de autoria e remove os vínculos com o leitor. Sessões e históricos de quiz ficam desvinculados do perfil e do ranking. Inscrições na newsletter, códigos de acesso e identidades de login são removidos. O fluxo também remove registros de contato associados ao e-mail.

A revisão de dados pessoais dentro de textos, PDFs e arquivos deve ser feita pela operação do site. A retenção de backups e o atendimento de obrigações legais seguem os prazos e as finalidades aplicáveis à instalação.

## Termos de uso

A base apresenta termos em `/termos-de-uso/` e no rodapé. Para substituir o texto, publique uma página editorial com o endereço `termos-de-uso`. Identifique o controlador e seu canal de atendimento, descreva as finalidades e os prazos aplicáveis e indique como pedir correções e outros direitos. As integrações, os canais e as obrigações legais variam por instalação.

A LGPD exige uma finalidade e uma base legal para conservar dados pessoais após o encerramento do tratamento. O Marco Civil define registros de acesso a aplicações como data, hora e IP. Nas operações abrangidas pelo art. 15, esses registros têm guarda sob sigilo por seis meses. O fluxo de exclusão evita manter um cadastro paralelo com nomes de usuário. Pedidos de autoridades exigem análise da base legal, do escopo e do prazo aplicáveis. [LGPD](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm) · [Marco Civil da Internet](https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2014/lei/l12965.htm)

O acompanhamento fica em **Operação → Privacidade**. Para relatórios do site, consulte **Operação → Estatísticas**.
