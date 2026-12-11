FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY flowforge ./flowforge
RUN pip install --no-cache-dir '.[api]' && useradd --create-home --uid 10001 forge && mkdir /data && chown forge:forge /data
USER forge
ENV FLOWFORGE_HOME=/data
EXPOSE 8000
CMD ["python", "-m", "flowforge", "serve", "--host", "0.0.0.0"]
