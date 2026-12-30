# Quiz e perguntas reutilizáveis

O [painel de gestão](features-admin.md) mantém o catálogo em `/admin/quiz/`. As perguntas aprovadas e ativas podem aparecer na área de estudo `/quiz/` e em publicações vinculadas.

## Criar perguntas

1. Informe o enunciado, a explicação e, se fizer sentido, a categoria e as tags.
2. Preencha entre duas e oito alternativas diferentes. Marque cada resposta correta na edição.
3. Para questões com várias corretas, use **Exigir todas as alternativas corretas** quando o leitor precisar marcar o conjunto completo. Com a opção desmarcada, uma ou mais corretas são aceitas se todas as escolhidas estiverem certas.
4. Salve e siga a aprovação editorial. O catálogo indica estado e quantidade de publicações vinculadas. A tela da pergunta mostra suas alternativas, as corretas e os usos.

| Alternativas marcadas corretas no painel | Interface pública | Regra |
| --- | --- | --- |
| Uma | Seletores únicos (radio) | Uma escolha por pergunta |
| Duas ou mais | Caixas de seleção (checkbox) | Uma ou mais escolhas, de acordo com a configuração acima |

O formulário público indica quantas alternativas o leitor pode selecionar. O servidor também valida a seleção nas questões de resposta única.

## Editar perguntas aprovadas

Abra uma pergunta no catálogo e escolha **Editar pergunta**. Administradores podem editar qualquer pergunta aprovada. Revisores podem editar as perguntas aprovadas de outros autores. É possível alterar o enunciado, a explicação, a categoria, as tags, as alternativas e a regra de correção.

A edição continua vinculada às publicações que usam a pergunta e entra nas próximas sessões. Sessões já iniciadas ou concluídas usam a versão recebida quando foram criadas. O painel registra a edição na auditoria.

## Estudo e publicações

O estudo permite selecionar categoria, tag e quantidade de perguntas. Em uma matéria, habilite o quiz na versão editorial, selecione perguntas do catálogo e publique a versão. Os dois fluxos usam a mesma apresentação e as mesmas regras de correção.

A sessão guarda as alternativas e a regra de correção do momento em que foi iniciada. O leitor pode responder, pular ou finalizar. O resultado permite revisar as respostas e refazer as erradas ou puladas. Finalizar encerra a sessão com as respostas já registradas.

## Acesso, histórico e ranking

O quiz aceita visitantes por padrão. O visitante usa a sessão do navegador e pode entrar para salvar um resultado concluído. A página **Meu desempenho** apresenta o histórico do leitor e a posição no ranking. O ranking contabiliza uma vez cada pergunta acertada pelo mesmo leitor.

Use `OWNPAPER_QUIZ_ATIVO` para habilitar o quiz e `OWNPAPER_QUIZ_REQUER_LOGIN=1` se a instalação exigir login. Os dados das sessões temporárias entram na rotina periódica de limpeza. [Configuração por ambiente](deployment/configuration.md)
