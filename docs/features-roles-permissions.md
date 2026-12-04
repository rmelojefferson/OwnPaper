# Papéis e permissões

O OwnPaper usa usuários Django e grupos editoriais. A verificação do painel exige uma conta ativa e segundo fator. O aceite de termos acompanha a política da instalação.

| Papel | Acesso |
| --- | --- |
| Administrador | Usuários, operação, privacidade, site e funções editoriais |
| Autor | Criação e edição dentro do escopo atribuído |
| Revisor | Revisão, decisões editoriais e de acervo conforme as regras do fluxo |
| Operador de comunicação | Operações de comunicação permitidas, como a caixa de entrada |
| Leitor | Sessão pública para comentar, avaliar e salvar resultados do quiz |

O administrador gerencia grupos, estado e identificação pública em **Preferências → Usuários**. Cada conta pode ajustar seus dados em **Minha conta** conforme a permissão. O nome de usuário tem unicidade sem distinção de maiúsculas. Nome e nome de usuário podem compor a identificação pública exibida.

Para convidar uma conta de painel pendente, use `python manage.py emitir_primeiro_acesso NOME_DE_USUARIO`. O link vale 72 horas. A reemissão revoga o link anterior. A conta de leitor pública pode usar código por e-mail e leitores de provedores habilitados seguem seu próprio fluxo.
