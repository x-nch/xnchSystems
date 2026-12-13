#!/usr/bin/env bash
set -euo pipefail

readonly MODEL_DIR="/home/x-nch/models/systemone/minicpm5-2b"
readonly MODEL_PATH="${MODEL_DIR}/MiniCPM5-2B-Q4_K_M.gguf"
readonly LLAMA_SERVER="/home/x-nch/opt/llama.cpp/build/bin/llama-server"
readonly MIN_FREE_BYTES=$((20 * 1024 * 1024 * 1024))
readonly PORTS=(8095 8096)

fail() {
	printf 'preflight: %s\n' "$*" >&2
	exit 1
}

command -v nvidia-smi >/dev/null 2>&1 || fail "nvidia-smi is not installed"

printf 'preflight: checking NVIDIA driver and CUDA visibility\n'
nvidia-smi >/dev/null || fail "nvidia-smi failed"
nvidia-smi -L >/dev/null || fail "nvidia-smi could not enumerate a CUDA-capable GPU"
[[ -x "${LLAMA_SERVER}" ]] || fail "llama-server runtime probe is missing: ${LLAMA_SERVER}"
if ! cuda_devices="$("${LLAMA_SERVER}" --list-devices 2>&1)"; then
	printf '%s\n' "${cuda_devices}" >&2
	fail "llama-server CUDA backend probe failed"
fi
[[ "${cuda_devices}" =~ CUDA[0-9]+: ]] || fail "llama-server did not expose a CUDA device"
printf '%s\n' "${cuda_devices}"

available_kib="$(df -Pk /home | awk 'NR == 2 { print $4 }')"
[[ "${available_kib}" =~ ^[0-9]+$ ]] || fail "could not determine free space for /home"
available_bytes=$((available_kib * 1024))
(( available_bytes >= MIN_FREE_BYTES )) || fail "/home has less than 20 GiB free"

mkdir -p "${MODEL_DIR}"
[[ -d "${MODEL_DIR}" && -w "${MODEL_DIR}" ]] || fail "model path is not writable: ${MODEL_PATH%/*}"
write_probe="$(mktemp "${MODEL_DIR}/.preflight-write.XXXXXX")"
rm -f -- "${write_probe}"

command -v ss >/dev/null 2>&1 || fail "ss is not installed"
port_filter="sport = :${PORTS[0]} or sport = :${PORTS[1]}"
listeners="$(ss -H -ltn "${port_filter}")"
[[ -z "${listeners}" ]] || fail "required loopback ports are already in use: ${listeners}"

printf 'preflight: driver, CUDA, disk, model path, and ports are usable\n'
