# Recipe for the API image: Linux + Python + our code (no FFmpeg needed here)
FROM python:3.12-slim

WORKDIR /app

# Libraries first: Docker reuses this layer when only our code changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./

# Don't run as root (the administrator) inside the container
RUN useradd --create-home appuser
USER appuser

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
# 0.0.0.0 = accept connections from outside the container
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
