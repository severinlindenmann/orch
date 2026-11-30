# orch publish docker app: listens on $HOST:$PORT, writes only to $DATA_DIR, runs as uid 61000 on a read-only root.
FROM rust:1-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev make && rm -rf /var/lib/apt/lists/*
WORKDIR /src
# dependency layer: only rebuilt when Cargo.toml/Cargo.lock change
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo 'fn main(){}' > src/main.rs && cargo build --release && rm -rf src target/release/server target/release/deps/server*
COPY src ./src
RUN cargo build --release

FROM debian:bookworm-slim
WORKDIR /app
COPY --from=build /src/target/release/server /app/server
COPY web /app/web
COPY demo-content /app/demo-content
ENV WEB_DIR=/app/web DEMO_DIR=/app/demo-content/content
# Listens on $HOST:$PORT (the host sets both). Content, cache and SQLite live in $DATA_DIR.
CMD ["/app/server"]
