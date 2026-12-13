#!/usr/bin/env bash
set -euo pipefail

readonly BASE_PYTHON="/home/x-nch/xnchSystems/xnch/.venv/bin/python"
readonly VENV_DIR="/home/x-nch/venvs/systemone"
readonly VENV_PYTHON="${VENV_DIR}/bin/python"
readonly MODEL_DIR="/home/x-nch/models/systemone/minicpm5-2b"
readonly MODEL_PATH="${MODEL_DIR}/MiniCPM5-2B-Q4_K_M.gguf"
readonly REPOSITORY="openbmb/MiniCPM5-2B-GGUF"
readonly FILENAME="MiniCPM5-2B-Q4_K_M.gguf"
readonly EXPECTED_SHA256="ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd"
readonly REQUIRED_PYTHON="3.13"
readonly HUGGINGFACE_HUB_VERSION="1.32.0"

download_attempted=false
download_complete=false

cleanup() {
	local status=$?
	if [[ "${download_attempted}" == true && "${download_complete}" != true ]]; then
		rm -f -- "${MODEL_PATH}" || true
	fi
	return "${status}"
}
trap cleanup EXIT

fail() {
	printf 'fetch_model: %s\n' "$*" >&2
	exit 1
}

command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is not installed"
command -v stat >/dev/null 2>&1 || fail "stat is not installed"
[[ -x "${BASE_PYTHON}" ]] || fail "base Python 3.13 environment is missing: ${BASE_PYTHON}"
if ! base_version="$("${BASE_PYTHON}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"; then
	fail "could not determine the base Python version: ${BASE_PYTHON}"
fi
[[ "${base_version}" == "${REQUIRED_PYTHON}" ]] || fail "base Python must be ${REQUIRED_PYTHON}, got ${base_version}"
mkdir -p "${MODEL_DIR}"

if [[ -e "${VENV_DIR}" || -L "${VENV_DIR}" ]]; then
	[[ -x "${VENV_PYTHON}" ]] || fail "existing System One environment is not a usable venv: ${VENV_DIR}"
	if ! venv_version="$("${VENV_PYTHON}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"; then
		fail "could not determine the System One Python version: ${VENV_PYTHON}"
	fi
	[[ "${venv_version}" == "${REQUIRED_PYTHON}" ]] || fail "System One environment must use Python ${REQUIRED_PYTHON}, got ${venv_version}"
else
	"${BASE_PYTHON}" -m venv "${VENV_DIR}"
	if ! venv_version="$("${VENV_PYTHON}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"; then
		fail "new System One environment has no usable Python: ${VENV_PYTHON}"
	fi
	[[ "${venv_version}" == "${REQUIRED_PYTHON}" ]] || fail "new System One environment must use Python ${REQUIRED_PYTHON}, got ${venv_version}"
fi

if [[ -f "${MODEL_PATH}" ]]; then
	existing_sha256="$(sha256sum "${MODEL_PATH}" | awk '{ print $1 }')"
	if [[ "${existing_sha256}" == "${EXPECTED_SHA256}" ]]; then
		byte_size="$(stat -c '%s' "${MODEL_PATH}")"
		download_complete=true
		printf 'fetch_model: verified existing model (%s bytes)\n' "${byte_size}"
		exit 0
	fi
	printf 'fetch_model: existing model failed checksum; removing it before retry\n' >&2
	rm -f -- "${MODEL_PATH}"
fi

"${VENV_PYTHON}" -m pip install --upgrade pip
"${VENV_PYTHON}" -m pip install "huggingface-hub==${HUGGINGFACE_HUB_VERSION}"
download_attempted=true
env REPOSITORY="${REPOSITORY}" FILENAME="${FILENAME}" MODEL_DIR="${MODEL_DIR}" \
	"${VENV_PYTHON}" -c 'import os; from huggingface_hub import hf_hub_download; print(hf_hub_download(repo_id=os.environ["REPOSITORY"], filename=os.environ["FILENAME"], local_dir=os.environ["MODEL_DIR"]))'
[[ -f "${MODEL_PATH}" ]] || fail "download completed without the expected file: ${MODEL_PATH}"

actual_sha256="$(sha256sum "${MODEL_PATH}" | awk '{ print $1 }')"
if [[ "${actual_sha256}" != "${EXPECTED_SHA256}" ]]; then
	rm -f -- "${MODEL_PATH}"
	fail "SHA-256 mismatch: expected ${EXPECTED_SHA256}, got ${actual_sha256}"
fi

byte_size="$(stat -c '%s' "${MODEL_PATH}")"
download_complete=true
printf 'fetch_model: verified %s (%s bytes)\n' "${MODEL_PATH}" "${byte_size}"
printf 'byte_size=%s\n' "${byte_size}"
