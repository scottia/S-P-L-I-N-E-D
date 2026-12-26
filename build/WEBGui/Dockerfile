FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SPLINED_STORAGE_ROOT=/v4_common
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY webgui webgui
ARG SOURCE_COMMIT
LABEL org.opencontainers.image.revision=$SOURCE_COMMIT
USER 1000:1000
EXPOSE 8080
CMD ["python", "-m", "uvicorn", "webgui.server:application", "--factory", "--host", "0.0.0.0", "--port", "8080"]
