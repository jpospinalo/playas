#!/usr/bin/env bash
# Despliega la aplicación RAG en ECS Fargate.
# Inicializa Terraform, publica las imágenes y aplica la infraestructura
# con los digests del backend y del frontend recién publicados.
#
# Uso:
#   ./scripts/deploy.sh [--new | --update]
#   Carga las cuentas de prueba faltantes al finalizar el despliegue.
#
# Requisitos:
#   - rag/infrastructure/terraform.tfvars con los destinos y referencias ECS
#   - Credenciales AWS exportadas en el entorno
set -euo pipefail
export AWS_PAGER="" AWS_CLI_AUTO_PROMPT=off

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
INFRA_DIR="${SCRIPT_DIR}/.."
REPO_DIR="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
# shellcheck source=../../../scripts/corpus_release.sh
source "${REPO_DIR}/scripts/corpus_release.sh"
# shellcheck source=../../../scripts/private_vector_access.sh
source "${REPO_DIR}/scripts/private_vector_access.sh"
source "${REPO_DIR}/scripts/terraform_deploy_plan.sh"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
# Coincide con local.name_prefix = var.project + "-" + var.environment (defaults)
NAME_PREFIX="rag-playas-prod"
case "${1:-}" in
  --new) MODE=new ;;
  --update) MODE=update ;;
  ''|--auto-approve) MODE=auto ;;
  *) echo "Uso: $0 [--new | --update]" >&2; exit 2 ;;
esac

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
[[ -s "${REPO_DIR}/data/seed_users.sql" ]] || {
  echo "Falta la semilla versionada de las cuentas de prueba." >&2
  exit 1
}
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

# ── 1. Terraform init y comprobación del estado ───────────────────────────────
log "Inicializando Terraform en rag/infrastructure..."
terraform_deploy_environment
terraform -chdir="${INFRA_DIR}" init -input=false -lockfile=readonly
CLUSTER_STATUS="$(aws ecs describe-clusters --clusters "${NAME_PREFIX}" \
  --query 'clusters[0].status' --output text --region "${REGION}")"
case "${CLUSTER_STATUS}" in
  ACTIVE) DETECTED_MODE=update ;;
  None|INACTIVE) DETECTED_MODE=new ;;
  *) echo "No se acreditó el estado del clúster ECS." >&2; exit 1 ;;
esac
if [[ "${MODE}" != auto && "${MODE}" != "${DETECTED_MODE}" ]]; then
  echo "El clúster ECS no corresponde al modo solicitado: ${MODE}." >&2
  exit 1
fi
MODE="${DETECTED_MODE}"

# ── 2. Infraestructura necesaria para construir las imágenes ─────────────────
APPLY_ARGS=(-var "legal_resolution_enabled=true"
            -var "chroma_host=${CHROMA_HOST_VAL}"
            -var "chroma_port=${CHROMA_PORT_VAL}"
            -var "ollama_base_url=${OLLAMA_URL_VAL}"
            -var "backend_vector_client_sg_id=${CLIENT_GROUP}")
RELEASE_ARGS=(-var "chroma_collection=${CORPUS_RELEASE_COLLECTION}"
              -var "ollama_embedding_model=${CORPUS_RELEASE_MODEL}")
service_revision() {
  local service="$1" revision
  revision="$(AWS_MAX_ATTEMPTS=1 aws ecs describe-services --cluster "${NAME_PREFIX}" \
    --services "${NAME_PREFIX}-${service}" --region "${REGION}" \
    --cli-connect-timeout 5 --cli-read-timeout 5 \
    --query 'services[?status==`ACTIVE`].taskDefinition | [0]' --output text)" || return 1
  [[ "${revision}" == arn:aws:ecs:*:task-definition/"${NAME_PREFIX}-${service}":* ]] || return 1
  printf '%s\n' "${revision}"
}
task_image_digest() {
  local revision="$1" container="$2" image digest
  image="$(AWS_MAX_ATTEMPTS=1 aws ecs describe-task-definition --task-definition "${revision}" \
    --region "${REGION}" --cli-connect-timeout 5 --cli-read-timeout 5 \
    --query "taskDefinition.containerDefinitions[?name=='${container}'].image | [0]" --output text)" || return 1
  digest="${image##*@}"
  [[ "${image}" == *@sha256:* && "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
  printf '%s\n' "${digest}"
}

PREVIOUS_ARGS=()
if [[ "${MODE}" == update ]]; then
  # Capture the exact image pins and collection from the ECS service revisions.
  if ! APP_REVISION="$(service_revision app)" ||
     ! FRONTEND_REVISION="$(service_revision frontend)" ||
     ! OLD_BACKEND="$(task_image_digest "${APP_REVISION}" backend)" ||
     ! OLD_FRONTEND="$(task_image_digest "${FRONTEND_REVISION}" frontend)"; then
    echo "No se acreditaron los dos digests previos para la vuelta atrás." >&2
    exit 1
  fi
  PREVIOUS_ARGS=(-var "backend_image_digest=${OLD_BACKEND}" -var "frontend_image_digest=${OLD_FRONTEND}")
  OLD_COLLECTION="$(aws ecs describe-task-definition --task-definition "${APP_REVISION}" --region "${REGION}" \
    --query "taskDefinition.containerDefinitions[?name=='backend'].environment | [0] | [?name=='CHROMA_COLLECTION'].value | [0]" \
    --output text)"
  OLD_MODEL="$(aws ecs describe-task-definition --task-definition "${APP_REVISION}" --region "${REGION}" \
    --query "taskDefinition.containerDefinitions[?name=='backend'].environment | [0] | [?name=='OLLAMA_EMBEDDING_MODEL'].value | [0]" \
    --output text)"
  [[ "${OLD_COLLECTION}" =~ ^rag_playas_gold_a_[a-f0-9]{12}$ && \
     -s "${REPO_DIR}/data/chroma-releases/gold-a-${OLD_COLLECTION##*_}/manifest.json" && \
     -n "${OLD_MODEL}" && "${OLD_MODEL}" != None ]] || {
    echo "No se acreditó la colección anterior para la vuelta atrás." >&2
    exit 1
  }
  PREVIOUS_ARGS+=(-var "chroma_collection=${OLD_COLLECTION}" -var "ollama_embedding_model=${OLD_MODEL}")
  log "Imágenes anteriores: backend ${OLD_BACKEND}, frontend ${OLD_FRONTEND}."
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
  [[ "${MODE}" == new ]] || {
    echo "Faltan las salidas del estado ECS existente. Actualización detenida." >&2
    exit 1
  }
  terraform_apply_reviewed "${INFRA_DIR}" new "${RECEIPT_DIR}/bootstrap.tfplan" \
    "${APPLY_ARGS[@]}" "${RELEASE_ARGS[@]}" \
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
terraform_apply_reviewed "${INFRA_DIR}" "${MODE}" "${RECEIPT_DIR}/release.tfplan" \
  "${APPLY_ARGS[@]}" "${RELEASE_ARGS[@]}" \
  -var "backend_image_digest=${BACKEND_DIGEST}" -var "frontend_image_digest=${FRONTEND_DIGEST}"

# ── 4. Verificar ECS y la web dentro del mismo plazo ─────────────────────────
CLUSTER="$(terraform -chdir="${INFRA_DIR}" output -raw ecs_cluster_name)"
ALB_URL="$(terraform -chdir="${INFRA_DIR}" output -raw alb_url)"
wait_for_web() {
  local expected_backend="$1" expected_frontend="$2"
  local deadline=$((SECONDS + 600)) stable backend_code frontend_code app_revision frontend_revision
  while (( SECONDS < deadline )); do
    if stable="$(AWS_MAX_ATTEMPTS=1 aws ecs describe-services --cluster "${CLUSTER}" \
      --services "${CLUSTER}-app" "${CLUSTER}-frontend" --region "${REGION}" \
      --cli-connect-timeout 5 --cli-read-timeout 5 --output text \
      --query 'length(services[?length(deployments)==`1` && desiredCount==runningCount && runningCount>`0`])')" &&
      [[ "${stable}" == 2 ]] &&
      backend_code="$(curl -q -fsS -o /dev/null -w '%{http_code}' --max-time 5 "${ALB_URL%/}/api/ready")" &&
      [[ "${backend_code}" == 200 ]] &&
      frontend_code="$(curl -q -fsS -o /dev/null -w '%{http_code}' --max-time 5 "${ALB_URL%/}/")" &&
      [[ "${frontend_code}" == 200 ]] &&
      app_revision="$(service_revision app)" &&
      frontend_revision="$(service_revision frontend)" &&
      [[ "$(task_image_digest "${app_revision}" backend)" == "${expected_backend}" ]] &&
      [[ "$(task_image_digest "${frontend_revision}" frontend)" == "${expected_frontend}" ]]; then
      return 0
    fi
    sleep 5
  done
  return 1
}

log "Esperando a ECS y comprobando /api/ready y / en el balanceador..."
if ! wait_for_web "${BACKEND_DIGEST}" "${FRONTEND_DIGEST}"; then
  warn "Atlas no quedó disponible en 600 segundos: ${ALB_URL}"
  if [[ "${MODE}" == update ]]; then
    log "Restaurando una vez las imágenes anteriores..."
    if terraform_apply_reviewed "${INFRA_DIR}" update "${RECEIPT_DIR}/rollback.tfplan" \
      "${APPLY_ARGS[@]}" "${PREVIOUS_ARGS[@]}" && wait_for_web "${OLD_BACKEND}" "${OLD_FRONTEND}"; then
      ok "Vuelta verificada: /api/ready y / responden con las imágenes anteriores."
    else
      warn "No se pudo verificar la vuelta a las imágenes anteriores."
    fi
  fi
  exit 1
fi
ok "HTTP 200 en /api/ready y /: ${ALB_URL}"
private_vector_profile "${REPO_DIR}" "${REGION}" --require-vectors --require-backend

TASK_ARN=$(aws ecs list-tasks \
  --cluster "${CLUSTER}" --service-name "${CLUSTER}-app" \
  --desired-status RUNNING --query 'taskArns[0]' --output text --region "${REGION}")
[[ "${TASK_ARN##*/}" =~ ^[0-9a-f]{32}$ ]] || {
  warn "No se encontró la tarea backend para cargar las cuentas de prueba."
  exit 1
}

EXPECTED_RECORDS="$(corpus_release_expected_records "${REPO_DIR}")"
corpus_release_verify_snapshot "${REGION}" "${CLUSTER}" "${TASK_ARN}" "${EXPECTED_RECORDS}"
ok "Procedencia verificada para ${EXPECTED_RECORDS} registros"

# ── 5. Cargar las cuentas de prueba faltantes ──────────────────────
printf -v seed_command '%q ' aws ecs execute-command \
  --cluster "${CLUSTER}" --task "${TASK_ARN}" --container backend \
  --interactive --region "${REGION}" --command "sh -c 'cd /app && exec python -B -m rag.api.seed_users'"
seed_deadline=$((SECONDS + 300))
seed_confirmed=0
while (( SECONDS < seed_deadline )); do
  seed_status=0
  SEED_RESULT=$(SHELL=/bin/bash timeout --kill-after=5s "$((seed_deadline - SECONDS))s" \
    script -q -e -c "${seed_command}" /dev/null </dev/null 2>&1) || seed_status=$?
  if [[ "${seed_status}" == 0 ]] && grep -Fxq 'ATLAS_TEST_USERS_READY' <<<"${SEED_RESULT//$'\r'/}"; then
    seed_confirmed=1
    ok "Cuentas de prueba disponibles"
    break
  fi
  if [[ "${seed_status}" != 124 && "${seed_status}" != 137 && "${seed_status}" != 0 && \
        "${SEED_RESULT}" != *TargetNotConnectedException* && \
        "${SEED_RESULT}" != *'Unable to start session'* ]]; then
    warn "Falló la carga de cuentas de prueba. Revisa los registros de la tarea."
    exit 1
  fi
  warn "ECS Exec no confirmó la carga de cuentas. Se reintentará dentro del plazo de cinco minutos."
  remaining=$((seed_deadline - SECONDS))
  (( remaining > 0 )) || break
  sleep "$((remaining < 15 ? remaining : 15))"
done
if [[ "${seed_confirmed}" == 0 ]]; then
  warn "No se confirmó la carga de cuentas de prueba."
  [[ "${MODE}" == update ]] || exit 1
  warn "Actualización disponible con las cuentas existentes."
fi

# ── 6. Resumen ────────────────────────────────────────────────────────────────
echo ""
echo -e "${bold}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${reset}"
echo -e "${bold}Despliegue completado${reset}"
echo ""
echo -e "  Modo: ${MODE} | Gold: ${CORPUS_RELEASE_COLLECTION} (${EXPECTED_RECORDS} registros)"
echo -e "  Backend: ${BACKEND_DIGEST}"
echo -e "  Frontend: ${FRONTEND_DIGEST}"
echo -e "  URL: ${ALB_URL}"
echo ""
echo -e "  Logs en tiempo real:"
echo -e "    aws logs tail /ecs/${CLUSTER}-app      --region ${REGION} --follow"
echo -e "    aws logs tail /ecs/${CLUSTER}-frontend --region ${REGION} --follow"
echo -e "${bold}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${reset}"
