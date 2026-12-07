# Build from the repository root: docker build -f deploy/Dockerfile -t hollownet:local .
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt /tmp/requirements.txt
# Patch base OS packages (openssl, zstd, shadow), then remove pip: the runtime
# needs only python and cryptography, and pip's vendored tree (urllib3, msgpack,
# a setuptools SBOM) is the only source of the remaining package alerts.
# hadolint ignore=DL3005
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && python -m pip uninstall --yes pip \
    && useradd --system --uid 10001 --home-dir /data hollownet \
    && mkdir -p /data/state /data/packs /data/custom \
    && chown -R hollownet:hollownet /data
WORKDIR /app
COPY hollownet/ /app/hollownet/
COPY --chmod=0755 deploy/entrypoint.sh /entrypoint.sh
# Runs unprivileged. Docker lets container users bind ports 80, 443, and 53.
USER hollownet
VOLUME ["/data/state", "/data/packs", "/data/custom"]
EXPOSE 80 443 53/udp 53/tcp
HEALTHCHECK --interval=30s --timeout=3s CMD ["python", "-c", "import urllib.request;urllib.request.urlopen('http://127.0.0.1/_hn/health',timeout=2)"]
ENTRYPOINT ["/entrypoint.sh"]
CMD ["serve"]
