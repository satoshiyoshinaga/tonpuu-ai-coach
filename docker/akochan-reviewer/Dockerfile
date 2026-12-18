# Multi-stage Dockerfile for mjai-reviewer + akochan (Linux)
FROM rust:1-bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libboost-all-dev \
    git \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src

# Clone akochan and build (ai_src -> root)
RUN git clone --depth 1 https://github.com/critter-mj/akochan.git /src/akochan \
    && if [ "$(uname -m)" = "aarch64" ]; then \
         sed -i 's/-mcmodel=medium/-fsigned-char/g' /src/akochan/ai_src/Makefile_Linux /src/akochan/Makefile_Linux; \
       fi
WORKDIR /src/akochan/ai_src
RUN make -f Makefile_Linux -j"$(nproc)"
WORKDIR /src/akochan
RUN make -f Makefile_Linux -j"$(nproc)"

# Clone mjai-reviewer and build release binary
RUN git clone --depth 1 https://github.com/Equim-chan/mjai-reviewer.git /src/mjai-reviewer
WORKDIR /src/mjai-reviewer
RUN cargo build --release

# Runtime image
FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libboost-system1.74.0 \
    libgomp1 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /src/mjai-reviewer/target/release/mjai-reviewer /usr/local/bin/mjai-reviewer
COPY --from=builder /src/akochan /app/akochan

ENV LD_LIBRARY_PATH="/app/akochan:/app/akochan/ai_src"

ENTRYPOINT ["mjai-reviewer"]
