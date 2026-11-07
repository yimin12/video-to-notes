# Shared image for the API and the pipeline workers.
FROM python:3.12-slim AS runtime

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir yt-dlp

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[server]"

# Whisper model weights cache (mounted volume) + shared media dir
ENV HF_HOME=/models VC_DATA_DIR=/data
VOLUME ["/models", "/data"]

# api:     uvicorn vconvert.server.api:app --host 0.0.0.0 --port 8000
# worker:  rq worker videos --url $REDIS_URL
CMD ["uvicorn", "vconvert.server.api:app", "--host", "0.0.0.0", "--port", "8000"]

# CI target: adds tests + pytest on top of the runtime image
FROM runtime AS test
RUN pip install --no-cache-dir pytest
COPY tests ./tests
CMD ["python", "-m", "pytest", "tests", "-q"]
