# Recipe for the worker image: Linux + Python + FFmpeg + our code
FROM python:3.12-slim

# FFmpeg is a normal program, not a Python library, so apt installs it
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Libraries first: Docker reuses this layer when only our code changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./

# Don't run as root (the administrator) inside the container
RUN useradd --create-home appuser
USER appuser

# Show the logs immediately instead of buffering them
ENV PYTHONUNBUFFERED=1
CMD ["python", "worker.py"]
