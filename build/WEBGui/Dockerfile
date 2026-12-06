FROM python:3.15-slim-bookworm
WORKDIR /app
COPY build/WEBGui/webgui/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
 && groupadd --gid 1000 splined \
 && useradd --uid 1000 --gid 1000 --no-create-home splined \
 && mkdir -p /splined/v2_common \
 && chown splined:splined /splined/v2_common
COPY build/WEBGui/webgui /app/webgui
COPY schema/media.sql schema/settings-ui.json schema/media-classification-settings.json schema/media-state-classification.json schema/comp-report-policy.json schema/lifecycle-policy.json /app/schema/
COPY schema/storage-layout.json /app/schema/
COPY build/WEBGui/docker/config.example.toml /app/build/WEBGui/docker/config.example.toml
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 SPLINED_WEB_HOST=0.0.0.0 SPLINED_WEB_PORT=8080 SPLINED_STORAGE_ROOT=/splined/v2_common
USER splined
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health',timeout=4)"
CMD ["python", "-m", "webgui"]
