FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SPLINED_STORAGE_ROOT=/splined/v4_common
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY webgui webgui
COPY docker_start.py ./
ARG SOURCE_COMMIT
LABEL org.opencontainers.image.revision=$SOURCE_COMMIT
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=20s --timeout=5s --start-period=75s --retries=3 CMD ["python", "-c", "from http.client import HTTPConnection; c=HTTPConnection('127.0.0.1',8080,timeout=4); c.request('GET','/api/health'); raise SystemExit(c.getresponse().status != 200)"]
ENTRYPOINT ["python", "/app/docker_start.py"]
CMD ["python", "-m", "uvicorn", "webgui.server:application", "--factory", "--host", "0.0.0.0", "--port", "8080"]
