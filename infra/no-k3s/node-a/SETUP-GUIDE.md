# Node-A Security Research Node — Setup Guide

## Overview

**Target:** Node-A (gate7, 192.168.1.10)
**Purpose:** AI-powered security reconnaissance platform

**Requirements:**
- GPU: NVIDIA GTX 1650 (4GB VRAM)
- Disk: 745GB available
- OS: Ubuntu 22.04 LTS or macOS 13+
- RAM: 8GB minimum

## Installation

### Step 1: Install Dependencies

```bash
# SSH into node-a
ssh x-nch@192.168.1.10

# Create directory structure
mkdir -p ~/models/security-node-a/{tools,scraping,agent,tests,logs,configs}

# Install Python dependencies (in virtual environment)
cd ~/models/security-node-a
python3 -m venv .venv
.venv/bin/pip install playwright httpx beautifulsoup4 markdownify pytest huggingface_hub

# Install Playwright browsers
.venv/bin/playwright install chromium

# Install OSINT tools (macOS)
brew install theharvester recon-ng dataminer
```

### Step 2: Download Model

```bash
cd ~/models/security-node-a

# Download Llama-3-8B-Instruct (Q4_K_M quantization)
.venv/bin/huggingface-cli download meta-llama/Meta-Llama-3-8B-Instruct \
  --local-dir ./llama3-8b-instruct \
  --local-dir-use-symlinks False \
  --q-quantize bitsandbytes_4
```

### Step 3: Setup Services

```bash
# Copy systemd services
sudo cp /home/x-nch/xnchSystems/infra/no-k3s/node-a/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable llama-server.service completion.service security-scraper.service security-agent.service
sudo systemctl start llama-server.service completion.service security-scraper.service security-agent.service

# Verify services
systemctl status llama-server.service
journalctl -u llama-server.service -f
```

## Usage

### API Endpoints

- `http://192.168.1.10:8080/scan` — Run security scans
- `http://localhost:8081/completion` — AI completions
- `http://localhost:8082/scrape` — Web scraping
- `http://localhost:8083/health` — Health check

### Example Commands

```bash
# Scan target
curl -X POST http://localhost:8080/scan \
  -H "Content-Type: application/json" \
  -d '{"target":"example.com","scan_type":"vuln_scan"}'

# AI analysis
curl -X POST http://localhost:8081/completion \
  -H "Content-Type: application/json" \
  -d '{"prompt":"Analyze this vulnerability report..."}'
```

## Security Considerations

- Rate limiting: 10 requests/minute
- IP rotation: 3 user agents
- Data retention: 30 days
- Logging: Enable verbose logging

## Troubleshooting

### Model not loading
```bash
# Verify model file
ls -lh ~/models/security-node-a/llama3-8b-instruct/
```

### Scraper failing
```bash
# Reinstall Playwright browsers
.venv/bin/playwright install chromium --force
```

### High memory usage
```bash
# Reduce context size
# Edit llama-server.service to use smaller context
```

## Support

For issues or questions, refer to:
- Setup guide: This file
- API documentation: See service files
- Logs: `journalctl -u <service-name> -n 50`
