FROM python:3.12-alpine
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HUB_DATA_DIR=/data HUB_ALLOW_LOCAL_SETUP=0
WORKDIR /app
COPY vendor/ /vendor/
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --no-index --find-links=/vendor -r requirements.txt && rm -rf /vendor
COPY app/ /app/app/
EXPOSE 18766
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "18766", "--no-access-log", "--no-proxy-headers"]
