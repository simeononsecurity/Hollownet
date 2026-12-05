# Build from the repository root: docker build -f deploy/Dockerfile -t hollownet:local .
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir "cryptography>=42"
WORKDIR /app
COPY hollownet/ /app/hollownet/
COPY deploy/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
VOLUME ["/data/state", "/data/packs"]
EXPOSE 80 443 53/udp 53/tcp
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1/_hn/health',timeout=2)"
ENTRYPOINT ["/entrypoint.sh"]
CMD ["serve"]
