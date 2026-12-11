FROM ghcr.io/ethanfel/vllm-sm120-unraid:0.5.0-rc3 AS controller
FROM vllm/vllm-openai:qwen4@sha256:5db74326d369be645e368454e81e0fd46e5bc0b383996254838bd776ebcd88ae
COPY --from=controller /usr/local/bin/vllm-on-demand-server /usr/local/bin/vllm-on-demand-server
COPY --from=controller /usr/local/share/vllm-on-demand/dashboard.html /usr/local/share/vllm-on-demand/dashboard.html
ENV MODEL_ID=Qwen/Qwen4-35B-A3B-FP8 \
    SERVED_MODEL_NAME=Qwen/Qwen4-35B-A3B-FP8 \
    HF_HOME=/models \
    MODEL_CACHE_DELETE_ENABLED=false
ENTRYPOINT ["python3", "/usr/local/bin/vllm-on-demand-server"]
CMD ["--listen-port", "8000", "--upstream-port", "8001", \
     "--idle-timeout", "600", "--load-timeout", "1200", "--idle-offload-mode", "stop", \
     "--min-free-vram-mib", "85000", "--comfyui-base-url", "http://host.docker.internal:8188", \
     "--", "vllm", "serve", "Qwen/Qwen4-35B-A3B-FP8", "--revision", "96ea0a8503cae69ab63ba4710bce595e50d2998e", \
     "--served-model-name", "Qwen/Qwen4-35B-A3B-FP8", "--trust-remote-code", \
     "--host", "127.0.0.1", "--port", "8001", "--max-model-len", "262144", \
     "--max-num-seqs", "2", "--max-num-batched-tokens", "8192", "--gpu-memory-utilization", "0.85", \
     "--max-cudagraph-capture-size", "2", "--engram-config", "{\"cpu_offload\":false}", \
     "--limit-mm-per-prompt", "{\"image\":12,\"video\":0}", \
     "--mm-processor-kwargs", "{\"size\":{\"shortest_edge\":65536,\"longest_edge\":2097152}}", "--kv-cache-dtype", "fp8", \
     "--attention-config.indexer_kv_dtype", "fp8", "--enable-auto-tool-choice", "--tool-call-parser", "qwen4", \
     "--reasoning-parser", "qwen4", "--default-chat-template-kwargs", "{\"reasoning_effort\":\"off\"}"]
