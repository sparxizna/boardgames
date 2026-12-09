FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TI4_DB_PATH=/data/ti4.sqlite
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py storage.py galaxy.py test_setup.py ./
COPY static ./static
COPY data ./data
RUN pip install --no-cache-dir httpx==0.28.1 && env -u DATABASE_URL TI4_DB_PATH=/tmp/ti4-build-test.sqlite python test_setup.py && rm -f /tmp/ti4-build-test.sqlite* && mkdir -p /data
EXPOSE 10000
CMD ["sh", "-c", "if [ -n \"$TI4_SMOKE_KEY\" ]; then python test_setup.py --live & fi; exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-10000} --proxy-headers"]
