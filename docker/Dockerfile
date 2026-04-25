FROM python:3.12-slim

# Avito MCP Dev Image — Python development environment for debugging API interactions

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    jq \
    vim-tiny \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY src/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /workspace

CMD ["bash"]
