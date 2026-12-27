FROM python:3.14.4-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 PIP_NO_CACHE_DIR=1 PYTHONPATH=/app/assistant_api
WORKDIR /app
RUN groupadd -g 10001 app && useradd -u 10001 -g app -M app && mkdir -p /data && chown app:app /data
COPY requirements-runtime.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY assistant_api /app/assistant_api
USER 10001:10001
EXPOSE 9991
CMD ["python", "-m", "uvicorn", "api:app", "--app-dir", "assistant_api", "--host", "0.0.0.0", "--port", "9991"]
