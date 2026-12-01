FROM ghcr.io/ggml-org/llama.cpp:server-vulkan
ARG LLAMA_SWAP_VERSION=278
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && \
    curl -fsSL "https://github.com/mostlygeek/llama-swap/releases/download/v${LLAMA_SWAP_VERSION}/llama-swap_${LLAMA_SWAP_VERSION}_linux_amd64.tar.gz" \
      | tar -xz -C /usr/local/bin llama-swap && \
    chmod +x /usr/local/bin/llama-swap && \
    ln -sf "$(command -v llama-server || echo /app/llama-server)" /usr/local/bin/llama-server && \
    rm -rf /var/lib/apt/lists/*
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/llama-swap"]
CMD ["-config", "/app/config.yaml", "-listen", ":8080"]
