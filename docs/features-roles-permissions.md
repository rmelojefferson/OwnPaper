# Papéis e permissões

O OwnPaper usa usuários Django e grupos editoriais. A verificação do painel exige uma conta ativa e segundo fator. O aceite de termos acompanha a política da instalação.

| Papel | Acesso |
| --- | --- |
| Administrador | Usuários, operação, privacidade, site e funções editoriais |
| Autor | Criação e edição dentro do escopo atribuído |
| Revisor | Revisão, decisões editoriais e de acervo, e edição dos próprios rascunhos criados a partir de propostas aceitas |
| Editor de propostas externas | Acesso às propostas e edição dos próprios rascunhos criados a partir de propostas aceitas |
| Operador de comunicação | Operações de comunicação permitidas, como a caixa de entrada |
| Leitor | Sessão pública para comentar, avaliar e salvar resultados do quiz |

Em **Preferências → Usuários**, o superusuário gerencia contas e atribui papéis no cadastro existente. Nome de usuário e e-mail são únicos em toda a instalação, sem distinção de maiúsculas. O mesmo cadastro pode ler, enviar propostas e receber papéis de autoria, revisão ou gestão. Contas com acesso ao painel alteram a identidade mediante uma sessão autenticada com dois fatores. Nome e nome de usuário podem compor a identificação pública exibida.

Para convidar uma conta de painel pendente, use `python manage.py emitir_primeiro_acesso NOME_DE_USUARIO`. O link vale 72 horas. A reemissão revoga o link anterior. A conta de leitor pública pode usar código por e-mail e leitores de provedores habilitados seguem seu próprio fluxo.

O cadastro de um autenticador mostra um código único de recuperação. Guarde-o em local seguro. A troca exige esse código e a senha. O novo aplicativo precisa confirmar um código TOTP para substituir o anterior. A conclusão invalida o código de recuperação anterior e exibe um novo. Contas já configuradas podem preparar um código em **Minha conta → Código de recuperação**.
