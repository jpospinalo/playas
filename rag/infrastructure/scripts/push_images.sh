#!/usr/bin/env bash
# Construye las imágenes del backend y frontend y las sube a ECR.
# Uso: ./scripts/push_images.sh [TAG]
# Ejemplo: ./scripts/push_images.sh v1.2.0
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
RAG_DIR="${REPO_DIR}/rag"
# shellcheck source=../../../scripts/corpus_release.sh
source "${REPO_DIR}/scripts/corpus_release.sh"

# También protege la ejecución directa de este constructor.
corpus_release_check_local "${REPO_DIR}" >/dev/null
GOLD_PACKAGE="${REPO_DIR}/data/chroma-releases/${CORPUS_RELEASE_PACKAGE}"

# El Dockerfile también se usa en Compose. Preparar solo sus insumos para ECS
# mantiene la procedencia fuera del checkout y del contexto del frontend.
BACKEND_CONTEXT="$(mktemp -d)"
trap 'rm -rf -- "${BACKEND_CONTEXT}"' EXIT
mkdir -p "${BACKEND_CONTEXT}/backend"
cp "${RAG_DIR}/.dockerignore" "${RAG_DIR}/pyproject.toml" "${RAG_DIR}/uv.lock" "${BACKEND_CONTEXT}/"
cp "${RAG_DIR}/docker/Dockerfile.backend" "${BACKEND_CONTEXT}/Dockerfile"
cp "${RAG_DIR}/backend/pyproject.toml" "${BACKEND_CONTEXT}/backend/"
cp -R "${RAG_DIR}/backend/rag" "${BACKEND_CONTEXT}/backend/"
# Docker copia estos modos al runtime; appuser debe poder leer el paquete.
chmod -R go=rX "${BACKEND_CONTEXT}/backend/rag"
PACKAGED_PROVENANCE="${BACKEND_CONTEXT}/backend/rag/PROCEDENCIA_GOLD_A.json"
install -m 0444 "${GOLD_PACKAGE}/PROCEDENCIA_GOLD_A.json" "${PACKAGED_PROVENANCE}"
install -m 0444 "${REPO_DIR}/data/seed_users.sql" "${BACKEND_CONTEXT}/backend/rag/seed_users.sql"

# Cotejar los bytes del contexto Docker con el manifiesto verificado.
PYTHON="$(corpus_release_python "${REPO_DIR}")"
"${PYTHON}" -I -S -B - "${GOLD_PACKAGE}/manifest.json" "${PACKAGED_PROVENANCE}" <<'PYHASH'
import hashlib
import json
from pathlib import Path
import sys

manifest = json.loads(Path(sys.argv[1]).read_bytes())
expected = manifest["files"]["PROCEDENCIA_GOLD_A.json"]["sha256"]
with Path(sys.argv[2]).open("rb") as provenance:
    actual = hashlib.file_digest(provenance, "sha256").hexdigest()
if actual != expected:
    raise SystemExit("La huella de la procedencia en el contexto Docker no coincide con Gold A.")
PYHASH

TAG="${1:-latest}"
RECEIPT_DIR="${ECS_IMAGE_RECEIPT_DIR:-}"
if [[ -n "${RECEIPT_DIR}" && ( ! -d "${RECEIPT_DIR}" || ! "${TAG}" =~ ^deploy-[0-9a-f]{32}$ ) ]]; then
  echo "La publicación administrada requiere un directorio de recibos y una etiqueta de ejecución." >&2
  exit 1
fi
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
ECR_BASE="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"

# Obtener URLs de ECR y la URL pública del ALB desde los outputs de Terraform
BACKEND_REPO=$(terraform -chdir="${SCRIPT_DIR}/.." output -raw ecr_backend_url)
FRONTEND_REPO=$(terraform -chdir="${SCRIPT_DIR}/.." output -raw ecr_frontend_url)
ALB_URL=$(terraform -chdir="${SCRIPT_DIR}/.." output -raw alb_url)

echo "▶ Login en ECR..."
aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "${ECR_BASE}"

echo "▶ Construyendo backend → ${BACKEND_REPO}:${TAG}"
docker build \
  -t "${BACKEND_REPO}:${TAG}" \
  "${BACKEND_CONTEXT}"

echo "▶ Verificando la importación del backend con el usuario de la imagen"
docker run --rm --pull=never --network=none --read-only --entrypoint python \
  "${BACKEND_REPO}:${TAG}" -Bc 'import os; assert os.geteuid() != 0; import rag.api.main'

echo "▶ Construyendo frontend → ${FRONTEND_REPO}:${TAG}"
# NEXT_PUBLIC_API_URL se inyecta en build-time (Next.js la inlinea en el bundle
# del cliente) — sin esto el frontend queda apuntando al valor por defecto
# (http://localhost:8080) y el navegador del usuario no puede alcanzarlo.
docker build \
  --build-arg NEXT_PUBLIC_API_URL="${ALB_URL}" \
  -f "${RAG_DIR}/docker/Dockerfile.frontend" \
  -t "${FRONTEND_REPO}:${TAG}" \
  "${RAG_DIR}"

echo "▶ Subiendo imágenes a ECR..."
if [[ -n "${RECEIPT_DIR}" ]]; then
  push_and_record_digest() {
    local image="$1" receipt="$2" output digest
    output="$(docker push "${image}:${TAG}")"
    printf '%s\n' "${output}"
    digest="$(awk -v tag="${TAG}:" '$1 == tag && $2 == "digest:" { print $3 }' <<< "${output}")"
    [[ "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]] || {
      echo "La publicación de ${image} no devolvió un digest inequívoco." >&2
      return 1
    }
    printf '%s\n' "${digest}" > "${receipt}"
  }
  push_and_record_digest "${FRONTEND_REPO}" "${RECEIPT_DIR}/frontend-image-digest.txt"
  push_and_record_digest "${BACKEND_REPO}" "${RECEIPT_DIR}/backend-image-digest.txt"
else
  docker push "${BACKEND_REPO}:${TAG}"
  docker push "${FRONTEND_REPO}:${TAG}"
fi

echo "✓ Imágenes publicadas con tag '${TAG}'"
echo "  Backend:  ${BACKEND_REPO}:${TAG}"
echo "  Frontend: ${FRONTEND_REPO}:${TAG}"
