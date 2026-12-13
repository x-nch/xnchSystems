# Node-A System One Baseline

This directory records the hardware, model, and llama.cpp baseline for the
Node-A System One service. The scripts run on `node-a` and do not start or
modify XNCH services.

## Hardware gate

The approved Ubuntu driver is `nvidia-driver-595-open`. The baseline gate is:

```bash
hostname
lspci -nn | python3 -c 'import sys; [print(line, end="") for line in sys.stdin if "3D controller" in line]'
nvidia-smi
df -h /home
ss -ltn "sport = :8095 or sport = :8096"
```

The gate requires an NVIDIA driver, CUDA visibility, at least 20 GiB free on
`/home`, and unused loopback ports 8095 and 8096. The repository script
`scripts/preflight.sh` performs the same checks without starting a service.

## Model

The pinned model is `openbmb/MiniCPM5-2B-GGUF` /
`MiniCPM5-2B-Q4_K_M.gguf`, with the SHA-256 recorded in
`artifacts/minicpm5-2b.toml`. The remote artifact is:

```text
/home/x-nch/models/systemone/minicpm5-2b/MiniCPM5-2B-Q4_K_M.gguf
```

Use `scripts/fetch_model.sh` to create the dedicated Python environment,
download the artifact, verify its checksum, and remove a failed or partial
file. The script prints the exact byte size to record in the manifest.

## llama.cpp

The CUDA build is pinned by `artifacts/llama.cpp.lock`, which contains the
selected upstream `b*` tag and full commit. The remote source/build paths are:

```text
/home/x-nch/opt/llama.cpp
/home/x-nch/opt/llama.cpp/build
```

The first smoke test is a manual, loopback-only `llama-server` on port 8095
with one worker, 2,048 context tokens, and the model above. It verifies
`/health`, `/props`, GPU memory, and a one-token completion request with
`n_probs` covering the option letters. Stop the manually started runtime
after the checkpoint; no systemd unit is installed by this task.
