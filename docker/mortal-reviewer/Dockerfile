# Multi-stage Dockerfile for mjai-reviewer + Mortal v4 (CPU inference, ARM64/AMD64)
# Prerequisite: build akochan-reviewer:local first (provides mjai-reviewer binary):
#   docker build -t akochan-reviewer:local docker/akochan-reviewer
# Then build this image from repository root:
#   docker build -f docker/mortal-reviewer/Dockerfile -t mortal-reviewer:local .
#
# Note: Equim-chan/Mortal is licensed under AGPL-3.0 and is fetched at build time
# rather than vendored in this repository.

FROM rust:1-bookworm AS libriichi_builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    python3 \
    python3-dev \
    build-essential \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN git clone --depth 1 https://github.com/Equim-chan/Mortal.git /src/Mortal
WORKDIR /src/Mortal
RUN cargo build -p libriichi --lib --release

FROM akochan-reviewer:local AS reviewer_bin

FROM python:3.11-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    torch \
    toml \
    numpy \
    tqdm \
    tensorboard

WORKDIR /app

COPY --from=reviewer_bin /usr/local/bin/mjai-reviewer /usr/local/bin/mjai-reviewer
COPY --from=libriichi_builder /src/Mortal/mortal /app/mortal
COPY --from=libriichi_builder /src/Mortal/target/release/libriichi.so /app/mortal/libriichi.so
COPY docker/mortal-reviewer/config.toml /app/mortal/config.toml

# Allow loading custom fine-tuned checkpoints that omit metadata keys
RUN python3 -c "\
from pathlib import Path; \
p = Path('/app/mortal/mortal.py'); \
s = p.read_text(); \
s = s.replace('weights_only=True', 'weights_only=False'); \
s = s.replace(\"cfg = state['config']\", \"cfg = state.get('config', config)\"); \
s = s.replace(\"cfg['control'].get('version', 1)\", \"cfg.get('control', {}).get('version', 4)\"); \
s = s.replace(\"cfg['resnet']['num_blocks']\", \"cfg.get('resnet', {}).get('num_blocks', 40)\"); \
s = s.replace(\"cfg['resnet']['conv_channels']\", \"cfg.get('resnet', {}).get('conv_channels', 192)\"); \
p.write_text(s)"

RUN chmod +x /app/mortal/mortal

ENTRYPOINT ["mjai-reviewer"]
