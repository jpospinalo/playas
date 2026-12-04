#!/usr/bin/env bash
# Despliega la aplicación RAG en ECS Fargate.
# Inicializa Terraform, publica las imágenes y aplica la infraestructura
# con los digests del backend y del frontend recién publicados.
#
# Uso:
#   ./scripts/deploy.sh [--auto-approve]
#   SEED_NEW_DATABASE=1 habilita la semilla solo para una base nueva y vacía.
#
# Requisitos:
#   - rag/infrastructure/terraform.tfvars con los destinos y referencias ECS
#   - Credenciales AWS exportadas en el entorno
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
INFRA_DIR="${SCRIPT_DIR}/.."
REPO_DIR="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
# shellcheck source=../../../scripts/corpus_release.sh
source "${REPO_DIR}/scripts/corpus_release.sh"
# shellcheck source=../../../scripts/private_vector_access.sh
source "${REPO_DIR}/scripts/private_vector_access.sh"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
# Coincide con local.name_prefix = var.project + "-" + var.environment (defaults)
NAME_PREFIX="rag-playas-prod"
SEED_NEW_DATABASE="${SEED_NEW_DATABASE:-0}"
[[ "${SEED_NEW_DATABASE}" == "0" || "${SEED_NEW_DATABASE}" == "1" ]] || {
  echo "SEED_NEW_DATABASE debe ser 0 o 1." >&2
  exit 1
}

# ── Colores ───────────────────────────────────────────────────────────────────
bold='\033[1m'
green='\033[0;32m'
yellow='\033[1;33m'
reset='\033[0m'

log()  { echo -e "${bold}▶ $*${reset}"; }
ok()   { echo -e "${green}✓ $*${reset}"; }
warn() { echo -e "${yellow}⚠ $*${reset}"; }

# A direct ECS deploy must not activate a legacy tfvars collection or skip the
# package/profile check. Only concrete endpoint fields are read from tfvars.
corpus_release_check_local "${REPO_DIR}"
TFVARS="${INFRA_DIR}/terraform.tfvars"
[[ -f "${TFVARS}" ]] || { echo "Falta terraform.tfvars con destinos concretos." >&2; exit 1; }
CHROMA_HOST_VAL="$(corpus_release_tfvar "${TFVARS}" chroma_host)"
CHROMA_PORT_VAL="$(corpus_release_tfvar "${TFVARS}" chroma_port 8000)"
OLLAMA_URL_VAL="$(corpus_release_tfvar "${TFVARS}" ollama_base_url)"
CLIENT_GROUP="$(corpus_release_tfvar "${TFVARS}" backend_vector_client_sg_id)"
TF_REGION="$(corpus_release_tfvar "${TFVARS}" aws_region us-east-1)"
private_vector_require_region "${REGION}"
private_vector_tf_profile "${TFVARS}" "${REGION}"
ECS_REFERENCE_ACCOUNT="$(python3 -I -S -B "${REPO_DIR}/scripts/ecs_secret_refs.py" check "${TFVARS}" --region "${REGION}")"
# El lanzador despliega una entrega nueva usando los digests que acaba de publicar.
# Los pins manuales se reservan para planes de migración o reversión.
BACKEND_PIN="$(corpus_release_tfvar "${TFVARS}" backend_image_digest __UNPINNED__)"
FRONTEND_PIN="$(corpus_release_tfvar "${TFVARS}" frontend_image_digest __UNPINNED__)"
[[ "${BACKEND_PIN}" == __UNPINNED__ && "${FRONTEND_PIN}" == __UNPINNED__ && \
   -z "${TF_VAR_backend_image_digest+x}" && -z "${TF_VAR_frontend_image_digest+x}" ]] || {
  echo "Retira los pins manuales de backend y frontend antes de construir y desplegar imágenes nuevas." >&2
  exit 1
}
[[ "${TF_REGION}" == "${REGION}" && "${CHROMA_PORT_VAL}" == 8000 ]] || {
  echo "Región o puerto del despliegue privado inconsistente; no se contactan servicios." >&2
  exit 1
}
private_vector_profile "${REPO_DIR}" "${REGION}" --require-vectors \
  --chroma-host "${CHROMA_HOST_VAL}" --ollama-base-url "${OLLAMA_URL_VAL}" \
  --client-group "${CLIENT_GROUP}"
[[ "${VECTOR_ACCOUNT_ID}" == "${ECS_REFERENCE_ACCOUNT}" ]] || {
  echo "La cuenta AWS no coincide con las referencias ECS." >&2
  exit 1
}
corpus_release_wait_ollama "${REPO_DIR}" "${OLLAMA_URL_VAL}"
RECEIPT_DIR="$(corpus_release_receipt_directory verify)"
log "Verificando Gold y su modelo de consultas antes de activar la colección en ECS..."
corpus_release_restore "${REPO_DIR}" "${CHROMA_HOST_VAL}" "${CHROMA_PORT_VAL}" \
  "${OLLAMA_URL_VAL}" "${RECEIPT_DIR}/receipt.json" --verify-only
ok "Entrega verificada; recibo: ${RECEIPT_DIR}/receipt.json"

# ── Helpers de reconciliación ─────────────────────────────────────────────────
# Si un SG existe en AWS con distinto ID al del state (o sin estado), lo importa.
# Evita el error "already exists for VPC" en apply tras un destroy parcial.
reconcile_sg() {
  local resource="$1" sg_name="$2" vpc_id="$3"
  local aws_id state_id

  aws_id=$(aws ec2 describe-security-groups \
    --filters "Name=vpc-id,Values=${vpc_id}" "Name=group-name,Values=${sg_name}" \
    --query 'SecurityGroups[0].GroupId' --output text --region "${REGION}" 2>/dev/null)

  [[ -z "${aws_id}" || "${aws_id}" == "None" ]] && return 0

  state_id=$(terraform -chdir="${INFRA_DIR}" state show "${resource}" 2>/dev/null \
    | grep -E '^\s+id\s+=' | sed 's/.*"\(.*\)"/\1/')

  [[ "${state_id}" == "${aws_id}" ]] && return 0

  warn "SG '${sg_name}' existe en AWS (${aws_id}) pero el state tiene '${state_id:-<vacío>}' — reimportando..."
  terraform -chdir="${INFRA_DIR}" state rm "${resource}" 2>/dev/null || true
  terraform -chdir="${INFRA_DIR}" import "${resource}" "${aws_id}"
  ok "Importado ${resource} → ${aws_id}"
}

# ── 1. Terraform init ─────────────────────────────────────────────────────────
log "Inicializando Terraform en rag/infrastructure..."
terraform -chdir="${INFRA_DIR}" init -upgrade

# ── 1b. Reconciliar security groups con AWS ───────────────────────────────────
log "Verificando security groups existentes en AWS..."
VPC_ID=$(aws ec2 describe-vpcs \
  --filters "Name=isDefault,Values=true" \
  --query 'Vpcs[0].VpcId' --output text --region "${REGION}")

reconcile_sg "aws_security_group.alb"      "${NAME_PREFIX}-alb"      "${VPC_ID}"
reconcile_sg "aws_security_group.app"      "${NAME_PREFIX}-app"      "${VPC_ID}"
reconcile_sg "aws_security_group.efs"      "${NAME_PREFIX}-efs"      "${VPC_ID}"
reconcile_sg "aws_security_group.frontend" "${NAME_PREFIX}-frontend" "${VPC_ID}"

# ── 2. Infraestructura necesaria para construir las imágenes ─────────────────
APPLY_ARGS=(-var "chroma_collection=${CORPUS_RELEASE_COLLECTION}"
            -var "ollama_embedding_model=${CORPUS_RELEASE_MODEL}"
            -var "chroma_host=${CHROMA_HOST_VAL}"
            -var "chroma_port=${CHROMA_PORT_VAL}"
            -var "ollama_base_url=${OLLAMA_URL_VAL}"
            -var "backend_vector_client_sg_id=${CLIENT_GROUP}")
if [[ "${1:-}" == "--auto-approve" ]]; then
  APPLY_ARGS+=("-auto-approve")
fi

# En frío, los outputs del registro y del ALB se necesitan para el build.
# Esta aplicación inicial excluye las revisiones y servicios de ECS.
OUTPUTS="$(terraform -chdir="${INFRA_DIR}" output -json)"
PYTHON="$(corpus_release_python "${REPO_DIR}")"
BUILD_TARGETS_READY="$("${PYTHON}" -I -S -B -c '
import json, sys
outputs = json.load(sys.stdin)
keys = ("alb_url", "ecr_backend_url", "ecr_frontend_url")
print("yes" if all(outputs.get(k, {}).get("value") for k in keys) else "no")
' <<< "${OUTPUTS}")"
if [[ "${BUILD_TARGETS_READY}" == no ]]; then
  log "Preparando ECR y ALB para construir las imágenes..."
  terraform -chdir="${INFRA_DIR}" apply "${APPLY_ARGS[@]}" \
    -target=aws_ecr_repository.backend -target=aws_ecr_repository.frontend -target=aws_lb.main
fi

# ── 3. Publicar imágenes y aplicar la revisión de ECS ────────────────────────
RELEASE_TAG="deploy-$("${PYTHON}" -I -S -B -c 'import uuid; print(uuid.uuid4().hex)')"
log "Construyendo y subiendo imágenes a ECR..."
ECS_IMAGE_RECEIPT_DIR="${RECEIPT_DIR}" "${SCRIPT_DIR}/push_images.sh" "${RELEASE_TAG}"
FRONTEND_DIGEST="$(< "${RECEIPT_DIR}/frontend-image-digest.txt")"
BACKEND_DIGEST="$(< "${RECEIPT_DIR}/backend-image-digest.txt")"
[[ "${FRONTEND_DIGEST}" =~ ^sha256:[0-9a-f]{64}$ && \
   "${BACKEND_DIGEST}" =~ ^sha256:[0-9a-f]{64}$ ]] || {
  echo "Falta un digest de publicación válido. No se aplicará la revisión de ECS." >&2
  exit 1
}
log "Aplicando infraestructura ECS con backend ${BACKEND_DIGEST} y frontend ${FRONTEND_DIGEST}..."
terraform -chdir="${INFRA_DIR}" apply "${APPLY_ARGS[@]}" \
  -var "backend_image_digest=${BACKEND_DIGEST}" -var "frontend_image_digest=${FRONTEND_DIGEST}"

# ── 4. Verificar ECS ────────────────────────────────────────────────────────
CLUSTER=$(terraform -chdir="${INFRA_DIR}" output -raw ecs_cluster_name)

log "Esperando y comprobando la asociación privada de las tareas backend..."
aws ecs wait services-stable --cluster "${CLUSTER}" --services "${CLUSTER}-app" "${CLUSTER}-frontend" \
  --region "${REGION}"
private_vector_profile "${REPO_DIR}" "${REGION}" --require-vectors --require-backend

# ── 5. Semilla explícita para una base nueva ───────────────────────────
if [[ "${SEED_NEW_DATABASE}" == "1" ]]; then
  SEED_SQL="${REPO_DIR}/data/seed_users.sql"
  [[ -r "${SEED_SQL}" ]] || { warn "La semilla versionada no está disponible."; exit 1; }
  TASK_ARN=$(aws ecs list-tasks \
    --cluster "${CLUSTER}" --service-name "${CLUSTER}-app" \
    --desired-status RUNNING --query 'taskArns[0]' --output text --region "${REGION}")
  [[ -n "${TASK_ARN}" && "${TASK_ARN}" != "None" ]] || {
    warn "No se encontró la tarea PostgreSQL para inicializar la base."
    exit 1
  }

  # La comprobación y el INSERT comparten transacción y bloqueo.
  SEED_B64=$(
    {
      cat <<'GUARD_SQL'
BEGIN;
LOCK TABLE users, conversations, feedback, message_feedback IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM users) OR EXISTS (SELECT 1 FROM conversations)
    OR EXISTS (SELECT 1 FROM feedback) OR EXISTS (SELECT 1 FROM message_feedback) THEN
    RAISE EXCEPTION 'La base contiene datos y no admite la semilla';
  END IF;
END;
$$;
GUARD_SQL
      cat "${SEED_SQL}"
      printf '\nCOMMIT;\nSELECT %s;\n' "'ATLAS_SEED_INITIALIZED'"
    } | base64 | tr -d '\n'
  )
  if ! SEED_RESULT=$(aws ecs execute-command \
    --cluster "${CLUSTER}" --task "${TASK_ARN}" --container postgres \
    --interactive --region "${REGION}" \
    --command "sh -c 'echo ${SEED_B64} | base64 -d | psql -X -qAt -U atlas -d atlas -v ON_ERROR_STOP=1'" \
    </dev/null 2>&1) || ! grep -Fxq 'ATLAS_SEED_INITIALIZED' <<<"${SEED_RESULT//$'\r'/}"; then
    warn "La inicialización no quedó confirmada. Revisa el estado de la base antes de reintentar."
    exit 1
  fi
  ok "Usuarios semilla importados"
fi

# ── 6. Resumen ────────────────────────────────────────────────────────────────
ALB_URL=$(terraform -chdir="${INFRA_DIR}" output -raw alb_url)

echo ""
echo -e "${bold}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${reset}"
echo -e "${bold}Despliegue completado${reset}"
echo ""
echo -e "  URL: ${ALB_URL}"
echo ""
echo -e "  Logs en tiempo real:"
echo -e "    aws logs tail /ecs/${CLUSTER}-app      --region ${REGION} --follow"
echo -e "    aws logs tail /ecs/${CLUSTER}-frontend --region ${REGION} --follow"
echo -e "${bold}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${reset}"
