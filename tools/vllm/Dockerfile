# Dockerfile for vLLM Inference Server

# Base image with NVIDIA CUDA support
FROM nvidia/cuda:12.1.1-devel-ubuntu22.04

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive

# Install system dependencies
RUN apt-get update && apt-get install -y \
    python3-pip \
    python3-dev \
    git \
    && rm -rf /var/lib/apt/lists/*

# Install vLLM and other dependencies
RUN pip3 install --no-cache-dir vllm==0.19.0 \
    torch \
    torchvision \
    torchaudio \
    accelerate \
    sentencepiece \
    hf_transfer

# Set working directory
WORKDIR /app

# Copy any necessary configuration/scripts
# (In a real setup, you might copy your serve scripts here)

# Expose ports for the vLLM server
EXPOSE 8000 8001

# Default command (can be overridden by docker-compose or docker run)
# This is a placeholder. The actual command will be provided via docker-compose or CLI.
CMD ["python3", "-m", "vllm.entrypoints.openai.api_server", "--help"]