# Certbot with the Nimisto DNS-01 authenticator.
#
# The plugin is installed from this repository rather than from PyPI: pulling the
# published package would make an image tagged v1.0.0 contain whatever version
# PyPI serves at build time, and would not build at all before the first upload.
FROM certbot/certbot:v5.7.0

COPY . /tmp/certbot-dns-nimisto

RUN pip install --no-cache-dir /tmp/certbot-dns-nimisto \
    && rm -rf /tmp/certbot-dns-nimisto

# certbot's own entrypoint is inherited, so this image is a drop-in replacement
# for certbot/certbot with the authenticator already present.
