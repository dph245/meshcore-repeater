# Multi-architecture base: build natively on the verified target architecture.
FROM python:3.15.2-slim-bookworm@sha256:498829c717b1e59fc42f0e7865eafe4e04ca0f70a3769d4ae70ba218df54507c AS base
RUN python -m pip install --no-cache-dir --upgrade pip==26.3

FROM base AS builder
RUN apt-get update && apt-get install -y --no-install-recommends git gcc libc6-dev libffi-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /build
RUN python -m pip install --no-cache-dir setuptools==80.9.0 wheel==0.45.1
COPY requirements.lock .
RUN python -m pip wheel --no-cache-dir --no-build-isolation --wheel-dir /wheels -r requirements.lock
COPY pyproject.toml ./
COPY src/ ./src/
RUN python -m pip wheel --no-cache-dir --no-build-isolation --no-deps --wheel-dir /wheels .

FROM base
ARG BUILD_COMMIT=unknown
ARG RELEASE_TAG=unknown
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MESHCORE_STATUS=1 \
    BUILD_COMMIT=$BUILD_COMMIT RELEASE_TAG=$RELEASE_TAG
LABEL org.opencontainers.image.revision=$BUILD_COMMIT org.opencontainers.image.version=$RELEASE_TAG
COPY --from=builder /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --no-deps /wheels/*.whl && rm -rf /wheels \
    && mkdir -p /etc/meshcore-repeater /run/meshcore-repeater \
    && chown 10001:10001 /etc/meshcore-repeater /run/meshcore-repeater \
    && chmod 700 /etc/meshcore-repeater
USER 10001:10001
ENTRYPOINT ["python", "-m", "meshcore_repeater.runtime"]
CMD ["start"]
