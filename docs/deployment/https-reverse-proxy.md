# HTTPS e proxy reverso

O Compose expõe o aplicativo no loopback. Termine TLS em um proxy reverso e use o endereço local como destino. Exemplo de bloco dentro de um virtual host HTTPS do Nginx:

~~~nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
}
~~~

Configure a origem pública, os hosts e a origem CSRF para o domínio real. Defina `OWNPAPER_NATIVE_TRUST_HTTPS_PROXY=1` quando somente o proxy confiável puder alcançar o serviço e ele sobrescrever `X-Forwarded-Proto`. Use `OWNPAPER_NATIVE_PROXIES` para informar os endereços confiáveis que repassam o IP do visitante. Ajuste o limite de corpo no proxy para caber no limite de mídia da instalação.

Valide HTTPS, certificados, redirect de HTTP e cookies seguros antes de habilitar tráfego público. O proxy deve respeitar a sessão do painel e respostas privadas. [Configuração por ambiente](configuration.md)
