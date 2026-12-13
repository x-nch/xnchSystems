# i7 — gate7

Gateway node. Routes traffic from WiFi to the LAN where xnch-core lives, and can wake xnch-core via WoL.

## Hardware

- CPU: Intel Core i7
- OS: Ubuntu

## Network Interfaces

| Interface | Role | Address |
|-----------|------|---------|
| wlp4s0 | WiFi (uplink) | 192.168.1.8 |
| enxd0c0bf2f2dbe | LAN (to i9) | 192.168.50.1 |

## NAT Routing

gate7 performs NAT so xnch-core can reach the internet through the WiFi uplink. See [i7-nat-setup.sh](../configs/i7-nat-setup.sh) for the iptables setup.

To apply on boot, add the script to a systemd service or `/etc/rc.local`.

## Wake-on-LAN (wakecore)

gate7 is responsible for waking xnch-core. Use `wakeonlan` or `etherwake` targeting xnch-core's MAC address over `enxd0c0bf2f2dbe`:

```bash
wakeonlan -i 192.168.50.255 <xnch-core-MAC>
```

Or use the `wakecore` alias/script if configured.

## Static IP Setup (enxd0c0bf2f2dbe)

Netplan example (`/etc/netplan/01-lan.yaml`):

```yaml
network:
  version: 2
  ethernets:
    enxd0c0bf2f2dbe:
      addresses:
        - 192.168.50.1/24
```
