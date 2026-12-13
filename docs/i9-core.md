# i9 — xnch-core

Primary compute node. Runs all AI inference and self-hosted services.

## Hardware

| Component | Spec |
|-----------|------|
| CPU | Intel Core i9 (14th gen) |
| GPU | NVIDIA RTX 3090 24GB |
| RAM | 46GB |
| Storage | 1.8TB NVMe |

## Network

| Interface | Address | Gateway |
|-----------|---------|---------|
| enp3s0 | 192.168.50.2/24 | — (LAN only) |
| wlp4s0 | DHCP (192.168.1.x) | 192.168.1.1 (default) |

Internet access is via WiFi (wlp4s0, BSNL_Home). LAN (enp3s0) is used only for communication with gate7.

## Services

| Service | Version | Port | Notes |
|---------|---------|------|-------|
| Ollama | 0.16.2 | 11434 | Bound to 0.0.0.0; models at /home/ollama-models |
| Open WebUI | — | 8080 | Web frontend for Ollama |
| Claude Code | 2.1.87 | — | CLI |
| Docker | 29.3.1 | — | Container runtime |

## Ollama

- **systemd override**: [`configs/ollama-override.conf`](../configs/ollama-override.conf)
- **Models directory**: `/home/ollama-models`
- **Endpoint**: `http://192.168.50.2:11434` (accessible from gate7 and LAN)

To apply the override:

```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d/
sudo cp configs/ollama-override.conf /etc/systemd/system/ollama.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

## Open WebUI

Accessible at `http://192.168.50.2:8080` from the LAN.

## Netplan Setup

Two files under `/etc/netplan/`:

**`default.yaml`** — LAN static IP, no default route:
```yaml
network:
  version: 2
  renderer: networkd
  ethernets:
    enp3s0:
      dhcp4: false
      addresses:
        - 192.168.50.2/24
      nameservers:
        addresses: [8.8.8.8, 1.1.1.1]
```

**`wifi.yaml`** — WiFi DHCP, provides default route:
```yaml
network:
  version: 2
  renderer: networkd
  wifis:
    wlp4s0:
      dhcp4: true
      access-points:
        "BSNL_Home":
          password: "<password>"
```
