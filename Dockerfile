FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY server.py ./
COPY static/index.html static/style.css static/app.js ./static/

# 非 root 数值用户：容器只读运行，无需可写家目录。
USER 10001:10001

EXPOSE 8000

CMD ["python", "-B", "server.py", "--host", "0.0.0.0", "--port", "8000"]
