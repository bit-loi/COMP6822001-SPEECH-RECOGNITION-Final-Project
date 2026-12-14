# syntax=docker/dockerfile:1
# AmbatuCode execution engine (Fiber + WebSocket terminal + voice stub).
#
# The runtime image also contains the toolchains used by POST /api/run and the
# web terminal: Python 3, Node.js, Go, gcc/g++, and bash. Rust is not installed.
#
# Build from the repository root (the command map is shared with Python):
#   docker build -f backend-go/Dockerfile -t ambatucode/backend-go .
FROM golang:1.25-bookworm AS build

WORKDIR /src/backend-go

COPY backend-go/go.mod backend-go/go.sum ./
RUN go mod download

COPY backend-go/ ./
RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/ambatucode-engine .

FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PATH="/usr/local/go/bin:/home/sandbox/go/bin:${PATH}" \
    GOROOT=/usr/local/go \
    GOTOOLCHAIN=local \
    GOCACHE=/home/sandbox/.cache/go-build

# The code runner shells out to these binaries; curl is used by HEALTHCHECK.
RUN apt-get update && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        gcc \
        g++ \
        libc6-dev \
        nodejs \
        npm \
        python3 \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/bin/python3 /usr/local/bin/python

# Reuse the exact Go toolchain from the builder for `go run` in the sandbox.
COPY --from=build /usr/local/go /usr/local/go
COPY --from=build /out/ambatucode-engine /usr/local/bin/ambatucode-engine

# The command map is shared with the Python backend and loaded at startup.
COPY backend-python/services/command_map.json /etc/ambatucode/command_map.json

RUN useradd --create-home --uid 10001 sandbox \
    && mkdir -p /home/sandbox/workspace /home/sandbox/.cache/go-build \
    && chown -R sandbox:sandbox /home/sandbox

ENV AMBATUCODE_COMMAND_MAP=/etc/ambatucode/command_map.json \
    AMBATUCODE_WORKDIR=/home/sandbox/workspace

USER sandbox
WORKDIR /home/sandbox/workspace

EXPOSE 3002

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD curl -fsS http://127.0.0.1:3002/health || exit 1

CMD ["ambatucode-engine"]
