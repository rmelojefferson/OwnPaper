# Biblioteca de mídia

O painel recebe imagens, PDFs e vídeos em uma biblioteca privada. O envio passa por limites, validação do formato e sanitização. Quando o ClamAV está configurado, o arquivo também passa pela varredura definida para o fluxo.

| Tipo | Processamento |
| --- | --- |
| Imagens JPG, PNG e WebP | Validação e regravação com Pillow |
| PDFs | Leitura, reconstrução e rejeição de estruturas proibidas |
| Vídeos MP4 e WebM | Validação com FFprobe e reprocessamento com FFmpeg |
| SVG para logo | Conversão para PNG com librsvg em Configurações do site |

Arquivos comuns da biblioteca ficam pendentes até a decisão do revisor. As configurações administrativas de logo e imagem Pix usam o fluxo de validação e aprovação associado ao administrador. A imagem em cor automática deve ter transparência. Arquivos confidenciais têm acesso restrito.

Um arquivo aprovado só ganha acesso público quando referenciado por uma saída autorizada, como uma matéria publicada, página institucional ou logo ativo. O QR Pix usa a rota da página de apoio e segue a visibilidade definida no painel. [Configuração por ambiente](deployment/configuration.md)

Para executar o ClamAV integrado ao Compose, use o perfil `antivirus` e configure `OWNPAPER_CLAMAV_ENABLED=1` no arquivo privado da instalação. O scanner usa a rede interna e o volume de assinaturas. Valide o serviço antes de liberar os uploads.
