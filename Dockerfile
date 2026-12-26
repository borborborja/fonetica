# CPU deployment; model weights are downloaded into /models at first start.
FROM python:3.11.18-slim-bookworm

LABEL org.opencontainers.image.title="Fonètica" \
      org.opencontainers.image.description="Phonetic transcription and assisted Catalan/Spanish reading" \
      org.opencontainers.image.source="https://github.com/borborborja/fonetica" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OPENBLAS_NUM_THREADS=1 \
    PROVA_FONETICA_RUNTIME=/runtime \
    PROVA_FONETICA_MODELS=/models

RUN apt-get update \
    && apt-get install --no-install-recommends -y \
       ca-certificates ffmpeg libsndfile1 libgomp1 espeak-ng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.lock requirements-server.txt requirements-cpu.txt ./
# Explicit CPU wheels avoid downloading the CUDA runtime on Linux.
# The complete lock installs without dependency expansion so Whisper's Linux
# CUDA-only Triton extra is omitted. Flask/Waitress resolve their web additions.
RUN python -m pip install --no-cache-dir \
      --index-url https://download.pytorch.org/whl/cpu \
      torch==2.6.0 torchaudio==2.6.0 \
    && python -m pip install --no-cache-dir --no-deps -r requirements.lock \
    && python -m pip install --no-cache-dir -r requirements-server.txt -r requirements-cpu.txt -c requirements.lock

# .dockerignore is an allowlist: recordings, sessions, .env and models stay out.
COPY . /app/
RUN chmod 0555 /app/container-entrypoint.sh \
    && mkdir -p /models /runtime /sessions /data \
    && chown -R 1000:1000 /models /runtime /sessions /data

USER 1000:1000
EXPOSE 8765
ENTRYPOINT ["/app/container-entrypoint.sh"]
CMD ["python", "server.py", "--host", "0.0.0.0", "--port", "8765"]
