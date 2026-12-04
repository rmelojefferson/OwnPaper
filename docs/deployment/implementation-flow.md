# Fluxo de desenvolvimento e implantação

1. Identifique a rota, o template, os dados e o processo que servem o comportamento.
2. Faça a mudança na aplicação nativa e preserve os fluxos existentes. Quando necessário, mantenha migrações e comandos de importação compatíveis com instalações anteriores.
3. Valide a mudança em SQLite e PostgreSQL descartáveis. Verifique os fluxos públicos e administrativos relevantes no navegador.
4. Construa a imagem nativa para homologação. Aplique migrações, reinicie o serviço necessário e confirme os hashes dos arquivos estáticos na URL real.
5. Valide o backup e a estratégia de reversão antes de aplicar a mudança em produção.
6. Atualize os guias afetados e publique o código e a documentação após a conferência.

Consulte [Testes rápidos](../smoke-tests.md), [Homologação](homologacao-checklist.md) e [Publicação no GitHub](github-publication.md).
