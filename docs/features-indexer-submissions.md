# Indexador e submissões

## Indexador bibliográfico

O indexador é um catálogo de referências de uso geral. Use **Editorial → Indexador** para criar ou editar registros e autores e exportar os dados em CSV. A tela apresenta um modelo CSV. O site oferece busca e páginas de referência com citações e links para as fontes configuradas. Os comandos de migração podem importar registros de uma instalação anterior.

## Submissões públicas

A entrada de propostas começa desabilitada. Habilite `OWNPAPER_SUBMISSOES_ATIVAS` para abrir o fluxo em `/submissoes/`. O leitor entra com sua conta e envia um DOCX do Word ou um ODT do Writer de até 10 MB. O sistema valida o arquivo e gera uma cópia limpa em armazenamento privado. Propostas anteriores em PDF continuam acessíveis à equipe.

Na proposta, use **Visualizar manuscrito** para ler o texto e as tabelas no painel e **Baixar manuscrito** para anotar no Word ou no Writer. Registre o aceite, pedido de ajustes ou recusa em **Avaliação do texto**, na própria proposta. Nos pedidos de ajustes e recusas, informe o motivo e, se desejar, anexe um DOCX ou ODT comentado. A versão revisada fica no histórico privado e acompanha o e-mail. Se o conjunto de documentos exceder 15 MB, a mensagem traz links protegidos pela conta de leitor.

O administrador pode iniciar **Revisão por pares** e atribuir a versão atual a dois revisores. Um pedido de ajustes envia ao par um e-mail com link para o parecer e seu anexo no painel. Quando ambos concordam, a proposta recebe a decisão e o remetente é avisado. Se houver divergência, os revisores podem alterar seus pareceres ou o administrador pode enviar uma resposta consolidada de ajustes ou recusa. O aceite exige os dois pareceres favoráveis. Após o autor entregar outra versão, o administrador pode iniciar uma nova rodada.

Em **Operação → Configurações do site → Submissões**, escolha atribuição manual, botão de sorteio ou sorteio automático no recebimento do manuscrito. O sorteio usa duas contas ativas da equipe com e-mails distintos e exclui quem está na autoria. O modo automático também se aplica às versões reenviadas pelo mesmo autor. Com menos de duas contas aptas, o manuscrito fica aguardando atribuição no painel.

O autor envia as imagens separadamente, em JPG, PNG ou WebP. No manuscrito, marca o ponto de inserção com `[Inserir Figura 1 aqui]` e inclui a legenda, a fonte e os créditos quando se aplicarem. O nome do arquivo usa as palavras da legenda em minúsculas, separadas por hífens, com letras de a a z e números. Para “Praça central ao entardecer”, use `praca-central-ao-entardecer.jpg`. São aceitas até seis imagens de 10 MB cada, com limite de 15 MB no conjunto. Ao selecionar arquivos, o formulário avisa se algum exceder os limites e guarda os demais anexos aceitos. Para a capa, prefira 16:9, como 1600 × 900 px. Imagens horizontais, verticais e quadradas podem ser usadas no corpo da matéria.

O formulário traz orientações sobre título, subtítulo, resumo, palavras-chave, seções, notas, referências, tabelas e créditos. O administrador pode editar o texto na aba **Submissões** das configurações do site. Deixar o campo em branco oculta as orientações.

Após receber o manuscrito e os anexos, o site exibe uma confirmação com agradecimento, canal e prazo estimado de resposta. Os três textos podem ser editados na mesma seção. A configuração inicial informa o e-mail da conta de leitor e um prazo estimado de até 15 dias úteis.

O revisor visualiza cada imagem em um pop-up da proposta. A prévia compacta abre primeiro e o arquivo original pode ser aberto separadamente. É possível selecionar ou descartar a imagem no pop-up. Em uma proposta aceita, a criação do rascunho copia as imagens selecionadas para os anexos. Cada cópia passa pelo tratamento do acervo e fica pendente de aprovação em **Acervo → Mídia** antes de aparecer no site. O editor do rascunho pode voltar aos documentos pelo link **Arquivos da proposta**. A publicação segue o fluxo editorial. [Revisão de publicações](features-editorial-flow.md)

O envio exige uma sessão de leitor e vincula a autoria principal a essa conta. Para incluir coautores, busque por ao menos três caracteres do nome de usuário ou seis dígitos consecutivos do ORCID e adicione as contas encontradas. A busca aceita o ORCID completo e trechos com ou sem hífens. Novos nomes de usuário usam letras de a a z e números. O cadastro converte maiúsculas para minúsculas. A busca por ORCID respeita a opção de exibi-lo ou de permitir descobertas para coautoria em **Meu perfil de leitor**. Cada pessoa responde ao convite em **Minhas coautorias**. O rascunho só pode ser criado depois de todos responderem e traz as contas que confirmaram, na ordem indicada no envio.

Em **Meu perfil de leitor**, consulte o e-mail associado e confirme alterações com um código enviado ao novo endereço. Em **Minhas autorias**, o remetente acompanha o andamento das propostas e acessa as matérias publicadas em sua autoria. O painel administrativo da proposta oferece uma ficha por pessoa com os dados de cadastro.

Em **Configurações do site → Submissões**, ative a revisão cega para aplicá-la aos próximos envios. A equipe administrativa recebe os arquivos originais e libera, para cada versão de manuscrito, um DOCX ou ODT com o conteúdo revisado e sem dados de autoria. O OwnPaper regrava esse arquivo, limpando os metadados. Na fila e na proposta, o revisor vê um número em lugar do título original. Ele recebe a cópia liberada, e os arquivos originais e as imagens da proposta ficam disponíveis à equipe administrativa, que avalia o uso das imagens na matéria.

Nas configurações de submissões, o administrador pode exigir ORCID nas novas propostas. Antes da primeira alteração no painel, a regra segue `OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO`. Quando a regra está ativa, quem envia e cada coautor precisam ter identificadores distintos vinculados às respectivas contas de leitor. Cada pessoa pode autorizar o vínculo em **Meu perfil de leitor** pela integração ORCID da instalação. Quando o ORCID é opcional, o formulário aceita o preenchimento de um número ou link com validação de formato e dígito verificador.

Quando o ORCID é exigido no envio, o número informado sai com a assinatura na publicação e no PDF. Essa regra vale para aquela proposta, inclusive se a configuração do site mudar após o envio. Para o perfil público e as matérias com ORCID opcional, o autor controla a visibilidade em **Meu perfil de leitor** ou, no caso da equipe editorial, em **Minha conta**.

Após aceitar a proposta, o administrador pode liberar a ficha pública do autor no painel da submissão. O autor então pode preenchê-la em **Meu perfil de leitor → Minha ficha de autor**. Após salvar a ficha e ter uma matéria publicada, ele aparece em **Autores** e recebe um link na assinatura de suas matérias. O administrador pode retirar a liberação pela mesma tela da proposta.
