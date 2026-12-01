FROM ubuntu:24.04 AS build
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    git cmake build-essential pkg-config libcurl4-openssl-dev \
    libvulkan-dev glslc glslang-tools spirv-headers ca-certificates curl && \
    rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git clone --depth 1 https://github.com/ggml-org/llama.cpp.git .
RUN cmake -B build \
      -DGGML_VULKAN=ON \
      -DGGML_RPC=ON \
      -DGGML_NATIVE=OFF \
      -DGGML_AVX2=ON \
      -DLLAMA_BUILD_TESTS=OFF \
      -DLLAMA_BUILD_EXAMPLES=OFF \
      -DBUILD_SHARED_LIBS=ON && \
    cmake --build build --config Release --target llama-server ggml-rpc-server -j$(nproc)

FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
ARG LLAMA_SWAP_VERSION=278
RUN apt-get update && apt-get install -y --no-install-recommends \
    libcurl4 libgomp1 libvulkan1 mesa-vulkan-drivers ca-certificates curl && \
    curl -fsSL "https://github.com/mostlygeek/llama-swap/releases/download/v${LLAMA_SWAP_VERSION}/llama-swap_${LLAMA_SWAP_VERSION}_linux_amd64.tar.gz" \
      | tar -xz -C /usr/local/bin llama-swap && \
    chmod +x /usr/local/bin/llama-swap && \
    rm -rf /var/lib/apt/lists/*
COPY --from=build /src/build/bin/llama-server /usr/local/bin/llama-server
COPY --from=build /src/build/bin/ggml-rpc-server /usr/local/bin/ggml-rpc-server
RUN ln -sf /usr/local/bin/ggml-rpc-server /usr/local/bin/rpc-server
COPY --from=build /src/build/bin/*.so* /usr/local/lib/
RUN ldconfig
EXPOSE 8080 50052
ENTRYPOINT ["/usr/local/bin/llama-swap"]
CMD ["-config", "/app/config.yaml", "-listen", ":8080"]
