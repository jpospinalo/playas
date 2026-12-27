#!/usr/bin/env bash
# Instala o actualiza ATLAS desde una EC2 "bastion", siguiendo las
# instrucciones de despliegue automático descritas en el README del proyecto:
#
#   1. Infraestructura vectorial (ChromaDB + Ollama)  → vector-infraestructura/scripts/deploy.sh
#   2. Aplicación RAG en ECS Fargate                  → rag/infrastructure/scripts/deploy.sh
#
# La EC2 se usa solo como máquina de build/despliegue (corre Terraform, AWS
# CLI y Docker); la app final queda en ECS Fargate detrás del ALB, no en esta
# instancia.
#
# Requisitos locales:
#   - AWS CLI (credenciales del Learner Lab)
#   - Para una instalación nueva: complemento de Session Manager
#   - Git y Python >= 3.11; rama elegida limpia y HEAD publicado antes de modificar AWS
#   - Key pair "vockey" ya creado en EC2 y el archivo vockey.pem disponible localmente
#   - OPENAI_API_KEY habitual en el entorno o en rag/.env para un lab limpio
#   - Un perfil de referencias existente sigue disponible para despliegues administrados
#
# Uso:
#   ./scripts/deploy_bastion_ec2.sh
#   Usa la rama local publicada. DEPLOY_BRANCH permite exigir una rama específica.
#
# Variables opcionales:
#   KEY_FILE   Ruta al .pem (por defecto: vockey.pem en el repo o en el directorio personal)
#   AWS_REGION Región AWS (default: us-east-1)
#   KNOWN_HOSTS_FILE Clave pública preacreditada opcional. Por defecto se obtiene por SSM.
set +x
set -euo pipefail
export AWS_PAGER="" AWS_CLI_AUTO_PROMPT=off GIT_TERMINAL_PROMPT=0

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=corpus_release.sh
source "${SCRIPT_DIR}/corpus_release.sh"
# shellcheck source=private_vector_access.sh
source "${SCRIPT_DIR}/private_vector_access.sh"

PROJECT="rag-playas"
INSTANCE_NAME="${PROJECT}-bastion"
INSTANCE_TYPE="m4.large"
VOLUME_SIZE_GB=50
KEY_NAME="vockey"
if [[ -z "${KEY_FILE:-}" && -f "${REPO_DIR}/vockey.pem" ]]; then
  KEY_FILE="${REPO_DIR}/vockey.pem"
fi
KEY_FILE="${KEY_FILE:-${HOME}/vockey.pem}"
REGION="${AWS_REGION:-us-east-1}"
# LabRole es el rol preexistente en AWS Academy (ver rag/infrastructure/iam.tf);
# LabInstanceProfile es el instance profile estándar que lo expone a las EC2.
IAM_INSTANCE_PROFILE="LabInstanceProfile"
REPO_URL="https://github.com/jpospinalo/playas.git"
SSH_USER="ubuntu"
KNOWN_HOSTS_FILE="${KNOWN_HOSTS_FILE:-}"
SSH_OPTS=()
BOOTSTRAP_ONLY="${BOOTSTRAP_ONLY:-0}"

# ── Colores / helpers ──────────────────────────────────────────────────────
bold='\033[1m'; green='\033[0;32m'; yellow='\033[1;33m'; red='\033[0;31m'; reset='\033[0m'

LOCAL_STEP=0
LOCAL_TOTAL=8
step()  { LOCAL_STEP=$((LOCAL_STEP+1)); echo ""; echo -e "${bold}▶ [LOCAL ${LOCAL_STEP}/${LOCAL_TOTAL}] $*${reset}"; }
ok()    { echo -e "${green}✓ $*${reset}"; }
warn()  { echo -e "${yellow}⚠ $*${reset}"; }
fail()  { echo -e "${red}✗ $*${reset}"; exit 1; }

# ── 1. Validar prerrequisitos locales ──────────────────────────────────────
step "Validando prerrequisitos locales"

command -v aws >/dev/null 2>&1 || fail "aws CLI no está instalado."
command -v git >/dev/null 2>&1 || fail "git no está instalado."
command -v python3 >/dev/null 2>&1 || fail "Python 3 es necesario para las guardas de acceso."
private_vector_require_region "${REGION}" || fail "Región no admitida."
[[ "${BOOTSTRAP_ONLY}" == "0" || "${BOOTSTRAP_ONLY}" == "1" ]] || fail "BOOTSTRAP_ONLY debe ser 0 o 1."

# Both checks precede the first AWS operation. Ignored local credentials do
# not select code; only a clean, published commit of the selected branch can be deployed.
DEPLOY_BRANCH="${DEPLOY_BRANCH:-$(git -C "${REPO_DIR}" branch --show-current)}"
DEPLOY_COMMIT="$(corpus_release_published_head "${REPO_DIR}" "${REPO_URL}" "${DEPLOY_BRANCH}")" \
  || fail "Usa una copia limpia de una rama publicada en el repositorio de ATLAS."
corpus_release_check_local "${REPO_DIR}" || fail "El respaldo Gold fijado no pasó la comprobación local."
if [[ "${BOOTSTRAP_ONLY}" == "0" && ! -s "${REPO_DIR}/data/seed_users.sql" ]]; then
  fail "Falta la semilla versionada de las cuentas de prueba."
fi
ok "Código de ${DEPLOY_BRANCH} fijado: ${DEPLOY_COMMIT}; respaldo ${CORPUS_RELEASE_PACKAGE}"

CLUSTER_STATUS="$(aws ecs describe-clusters --clusters "${PROJECT}-prod" \
  --query 'clusters[0].status' --output text --region "${REGION}")"
case "${CLUSTER_STATUS}" in
  ACTIVE) UPDATE=1 ;;
  None|INACTIVE) UPDATE=0 ;;
  *) fail "No se pudo clasificar el clúster existente: ${CLUSTER_STATUS}." ;;
esac

# ── 2. Grupo del bastion ──────────────────────────────────────────────────
step "Buscando o creando el grupo del bastion"

VPC_ID=$(aws ec2 describe-vpcs --filters "Name=isDefault,Values=true" \
  --query 'Vpcs[0].VpcId' --output text --region "${REGION}")
[[ "${VPC_ID}" != "None" ]] || fail "No se encontró una VPC por defecto en ${REGION}."

SG_ID=$(aws ec2 describe-security-groups \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${INSTANCE_NAME}-sg" \
  --query 'SecurityGroups[0].GroupId' --output text --region "${REGION}")

# Discover and validate existing resources before creating anything.
# A stopped bastion is not a request to create another instance with its name.
INSTANCE_ID=$(aws ec2 describe-instances \
  --filters "Name=tag:Name,Values=${INSTANCE_NAME}" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].InstanceId' --output text --region "${REGION}")
[[ "$(printf '%s' "${INSTANCE_ID}" | wc -w | tr -d ' ')" -le 1 ]] \
  || fail "Hay varios bastion candidatos; conciliar antes de modificar recursos."

verify_bastion_association() {
  aws ec2 describe-instances --instance-ids "${INSTANCE_ID}" --region "${REGION}" \
    --query 'Reservations[].Instances[].{vpc:VpcId,groups:SecurityGroups[].GroupId,state:State.Name}' --output json \
    | python3 -I -S -B -c '
import json,sys
d=json.load(sys.stdin)
if len(d)!=1 or d[0]["vpc"]!=sys.argv[1] or d[0]["groups"]!=[sys.argv[2]]:
    raise SystemExit("El bastion no tiene la VPC y el grupo exclusivo esperados.")
if d[0]["state"] not in ("pending","running","stopping","stopped"):
    raise SystemExit("El estado del bastion existente no permite continuar.")
print(d[0]["state"])
' "${VPC_ID}" "${SG_ID}"
}
if [[ -n "${INSTANCE_ID}" && "${INSTANCE_ID}" != None ]]; then
  INSTANCE_STATE="$(verify_bastion_association)" || fail "Asociación/estado del bastion no acreditados."
fi
if [[ -n "${SG_ID}" && "${SG_ID}" != None ]]; then
  aws ec2 describe-network-interfaces --filters "Name=group-id,Values=${SG_ID}" \
    --region "${REGION}" --query 'NetworkInterfaces[].{instance:Attachment.InstanceId}' --output json \
    | python3 -I -S -B -c '
import json,sys
rows=json.load(sys.stdin)
if any(r.get("instance")!=sys.argv[1] for r in rows):
    raise SystemExit("El grupo bastion también autoriza otros miembros; no se modifican sus reglas.")
' "${INSTANCE_ID}" || fail "Miembros del grupo bastion no acreditados."
fi

update_existing_bastion() {
  [[ "${BOOTSTRAP_ONLY}" == "0" ]] || fail "El clúster de Atlas ya existe."
  [[ "${INSTANCE_ID}" =~ ^i-[0-9a-f]+$ && "${SG_ID}" =~ ^sg-[0-9a-f]+$ ]] \
    || fail "Atlas ya existe y falta su bastion acreditado. Recupera el bastion y sus estados antes de actualizar."
  aws ec2 describe-security-groups --group-ids "${SG_ID}" --region "${REGION}" \
    --query 'SecurityGroups[0]' --output json \
    | python3 -I -S -B "${SCRIPT_DIR}/private_vector_access.py" bastion-ingress \
    || fail "No se pudo acreditar el grupo del bastion."
  if [[ "${INSTANCE_STATE}" == stopping ]]; then
    aws ec2 wait instance-stopped --instance-ids "${INSTANCE_ID}" --region "${REGION}"
    INSTANCE_STATE=stopped
  fi
  if [[ "${INSTANCE_STATE}" == stopped ]]; then
    aws ec2 start-instances --instance-ids "${INSTANCE_ID}" --region "${REGION}" >/dev/null
  fi
  aws ec2 wait instance-running --instance-ids "${INSTANCE_ID}" --region "${REGION}"
  [[ "$(verify_bastion_association)" == running ]] || fail "Bastion encendido sin asociación acreditada."

  # Run Command uses the existing instance identity and sends no credentials.
  local deadline online parameters command_id invocation status
  deadline=$((SECONDS + 300))
  while :; do
    online="$(aws ssm get-connection-status --target "${INSTANCE_ID}" --region "${REGION}" \
      --query Status --output text)"
    [[ "${online}" == connected ]] && break
    (( SECONDS < deadline )) || fail "Session Manager no está disponible en el bastion existente."
    sleep 5
  done

  parameters="$(
    python3 -I -S -B -c '
import json, shlex, sys
region, commit, branch, repo, group = sys.argv[1:]
command = shlex.join(["sudo", "-n", "-H", "-u", "ubuntu", "env",
                      f"AWS_REGION={region}", f"DEPLOY_COMMIT={commit}",
                      f"DEPLOY_BRANCH={branch}", f"REPO_URL={repo}",
                      f"TF_VAR_bastion_security_group_id={group}", "bash", "-s"])
command += " <<" + chr(39) + "ATLAS_UPDATE" + chr(39) + "\n" + sys.stdin.read() + "ATLAS_UPDATE"
# Run Command returns a bounded tail. Keep the full log on the bastion.
commands = [
    "umask 077",
    "log=$(mktemp /var/tmp/atlas-update.XXXXXXXX) || exit 1",
    "{ " + command + "\n} > \"$log\" 2>&1",
    "result=$?",
    "tail -c 12000 \"$log\"",
    "printf \"Registro del despliegue: %s\\n\" \"$log\"",
    "exit \"$result\"",
]
print(json.dumps({"commands": commands, "executionTimeout": ["7200"]}))
' "${REGION}" "${DEPLOY_COMMIT}" "${DEPLOY_BRANCH}" "${REPO_URL}" "${SG_ID}" <<'EXISTING_BASTION'
set -euo pipefail
export AWS_PAGER="" AWS_CLI_AUTO_PROMPT=off GIT_TERMINAL_PROMPT=0
cd "${HOME}/playas" || { echo "Falta ~/playas en el bastion existente." >&2; exit 1; }
[[ "$(git rev-parse --show-toplevel)" == "$(pwd -P)" ]] || exit 1
exec 9>"${HOME}/.atlas-deploy.lock"
flock -n 9 || { echo "Ya hay un despliegue en curso." >&2; exit 1; }
tracked_changes="$(git status --porcelain --untracked-files=no)"
[[ -z "${tracked_changes}" ]] || {
  echo "El checkout del bastion tiene cambios versionados. Actualización detenida." >&2
  exit 1
}
app=rag/infrastructure
vector=vector-infraestructura
if [[ ! -s "${app}/terraform.tfvars" || ! -s "${app}/terraform.tfstate" ||
      ! -s "${vector}/terraform.tfstate" ]]; then
  echo "Falta el estado de Terraform o terraform.tfvars del despliegue existente." >&2
  exit 1
fi
app_state="$(terraform -chdir="${app}" state list)"
vector_state="$(terraform -chdir="${vector}" state list)"
for address in aws_ecs_service.app aws_ecs_service.frontend aws_efs_file_system.postgres; do
  grep -Fxq "${address}" <<< "${app_state}" || {
    echo "El estado ECS no contiene ${address}. Actualización detenida." >&2
    exit 1
  }
done
for address in aws_instance.chromadb aws_instance.ollama; do
  grep -Fxq "${address}" <<< "${vector_state}" || {
    echo "El estado vectorial no contiene ${address}. Actualización detenida." >&2
    exit 1
  }
done
git fetch --no-tags "${REPO_URL}" "refs/heads/${DEPLOY_BRANCH}"
[[ "$(git rev-parse FETCH_HEAD)" == "${DEPLOY_COMMIT}" ]] &&
  git merge-base --is-ancestor HEAD "${DEPLOY_COMMIT}" || {
    echo "El commit publicado cambió o no desciende del checkout del bastion." >&2
    exit 1
  }
git checkout --detach --no-overwrite-ignore "${DEPLOY_COMMIT}"
ATLAS_FULL_DEPLOY=1 ./vector-infraestructura/scripts/deploy.sh --reuse-existing </dev/null
./rag/infrastructure/scripts/deploy.sh --update </dev/null
printf 'Atlas actualizado en el bastion: %s\n' "${DEPLOY_COMMIT}"
EXISTING_BASTION
  )"
  command_id="$(aws ssm send-command --instance-ids "${INSTANCE_ID}" --region "${REGION}" \
    --document-name AWS-RunShellScript --parameters "${parameters}" \
    --query Command.CommandId --output text)"
  [[ "${command_id}" =~ ^[0-9a-f-]{36}$ ]] || fail "No se confirmó el envío a Session Manager."
  step "Esperando la actualización en Session Manager: ${command_id}"
  deadline=$((SECONDS + 7320))
  while (( SECONDS < deadline )); do
    if ! invocation="$(aws ssm get-command-invocation --command-id "${command_id}" \
      --instance-id "${INSTANCE_ID}" --region "${REGION}" --output json 2>&1)"; then
      [[ "${invocation}" == *InvocationDoesNotExist* ]] || fail "No se pudo comprobar el comando ${command_id}."
      sleep 5
      continue
    fi
    status="$(python3 -I -S -B -c 'import json, sys; print(json.load(sys.stdin)["Status"])' <<< "${invocation}")"
    case "${status}" in
      Pending|InProgress|Delayed|Cancelling) sleep 10 ;;
      *)
        python3 -I -S -B -c '
import json, sys
result = json.load(sys.stdin)
print(result["StandardOutputContent"], end="")
print(result["StandardErrorContent"], end="", file=sys.stderr)
' <<< "${invocation}"
        [[ "${status}" == Success ]] || fail "La actualización terminó con estado ${status} (${command_id})."
        return
        ;;
    esac
  done
  fail "No se confirmó el resultado de ${command_id}; consulta el comando antes de repetir."
}

if [[ "${UPDATE}" == 1 ]]; then
  update_existing_bastion
  exit 0
fi

command -v session-manager-plugin >/dev/null 2>&1 || fail "Instala el complemento de Session Manager."
[[ -f "${KEY_FILE}" ]] || fail "No se encontró el key pair local en ${KEY_FILE} (usa KEY_FILE=/ruta/vockey.pem)."
chmod 400 "${KEY_FILE}"

ECS_REFERENCES_B64=""
ECS_REFERENCE_ACCOUNT=""
ACADEMY_AUTO=0
DEPLOY_OPENAI_KEY=""
export -n DEPLOY_OPENAI_KEY
if [[ "${BOOTSTRAP_ONLY}" == "0" ]]; then
  ECS_TFVARS="${REPO_DIR}/rag/infrastructure/terraform.tfvars"
  private_vector_tf_profile "${ECS_TFVARS}" "${REGION}" || fail "Perfil de ECS inválido."
  if [[ -e "${ECS_TFVARS}" || -L "${ECS_TFVARS}" ]]; then
    ECS_CONFIG="$(python3 -I -S -B "${SCRIPT_DIR}/ecs_secret_refs.py" pack "${ECS_TFVARS}" --region "${REGION}")" \
      || fail "El perfil administrado de referencias ECS no es válido."
    IFS=' ' read -r ECS_REFERENCE_ACCOUNT ECS_REFERENCES_B64 <<< "${ECS_CONFIG}"
  else
    ACADEMY_AUTO=1
    ECS_REFERENCES_B64="$(python3 -I -S -B "${SCRIPT_DIR}/ecs_secret_refs.py" academy-pins "${ECS_TFVARS}" --region "${REGION}")"
    DEPLOY_OPENAI_KEY="$(corpus_release_read_openai_key "${REPO_DIR}/rag/.env")" \
      || fail "Usa la OPENAI_API_KEY habitual en el entorno o en rag/.env."
  fi
  unset OPENAI_API_KEY
  ACCOUNT_ID="$(aws sts get-caller-identity --region "${REGION}" --query Account --output text)"
  [[ "${ACCOUNT_ID}" =~ ^[0-9]{12}$ ]] || fail "No se pudo acreditar la cuenta AWS."
  if [[ "${ACADEMY_AUTO}" == "1" ]]; then
    ECS_REFERENCE_ACCOUNT="${ACCOUNT_ID}"
  fi
  [[ "${ACCOUNT_ID}" == "${ECS_REFERENCE_ACCOUNT}" && "${ECS_REFERENCES_B64}" =~ ^[A-Za-z0-9+/=]*$ ]] \
    || fail "La cuenta AWS no coincide con las referencias ECS o el perfil es inválido."
fi
unset OPENAI_API_KEY
ok "Prerrequisitos verificados"

if [[ -z "${SG_ID}" || "${SG_ID}" == "None" ]]; then
  SG_ID=$(aws ec2 create-security-group \
    --group-name "${INSTANCE_NAME}-sg" \
    --description "Bastion de despliegue de ${PROJECT} por Session Manager" \
    --vpc-id "${VPC_ID}" \
    --query 'GroupId' --output text --region "${REGION}")
  ok "Security group creado: ${SG_ID}"
else
  ok "Security group existente reutilizado: ${SG_ID}"
fi
[[ "${SG_ID}" =~ ^sg-[0-9a-f]+$ ]] || fail "ID del grupo bastion inválido."

# New groups have no ingress. Keep existing, restricted SSH rules intact.
aws ec2 describe-security-groups --group-ids "${SG_ID}" --region "${REGION}" \
  --query 'SecurityGroups[0]' --output json \
  | python3 -I -S -B "${SCRIPT_DIR}/private_vector_access.py" bastion-ingress \
  || fail "No se pudo acreditar el grupo del bastion."

# ── 3. AMI Ubuntu 24.04 ─────────────────────────────────────────────────────
step "Buscando AMI Ubuntu 24.04 LTS"

AMI_ID=$(aws ec2 describe-images \
  --owners 099720109477 \
  --filters "Name=name,Values=ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*" \
            "Name=virtualization-type,Values=hvm" \
  --query 'sort_by(Images, &CreationDate)[-1].ImageId' \
  --output text --region "${REGION}")
[[ "${AMI_ID}" != "None" ]] || fail "No se encontró una AMI de Ubuntu 24.04."
ok "AMI: ${AMI_ID}"

# ── 4. Lanzar (o reutilizar) la instancia EC2 ──────────────────────────────
step "Lanzando instancia EC2 (${INSTANCE_TYPE}, ${VOLUME_SIZE_GB}GB, key=${KEY_NAME})"

if [[ -n "${INSTANCE_ID}" && "${INSTANCE_ID}" != "None" ]]; then
  [[ "${INSTANCE_STATE}" == pending || "${INSTANCE_STATE}" == running ]] \
    || fail "El bastion de preparación está apagado."
  ok "Reutilizando instancia existente: ${INSTANCE_ID}"
else
  INSTANCE_ID=$(aws ec2 run-instances \
    --image-id "${AMI_ID}" \
    --instance-type "${INSTANCE_TYPE}" \
    --key-name "${KEY_NAME}" \
    --security-group-ids "${SG_ID}" \
    --iam-instance-profile "Name=${IAM_INSTANCE_PROFILE}" \
    --block-device-mappings "[{\"DeviceName\":\"/dev/sda1\",\"Ebs\":{\"VolumeSize\":${VOLUME_SIZE_GB},\"VolumeType\":\"gp3\",\"DeleteOnTermination\":true}}]" \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${INSTANCE_NAME}}]" \
    --query 'Instances[0].InstanceId' --output text --region "${REGION}")
  ok "Instancia creada: ${INSTANCE_ID}"
fi

[[ "${INSTANCE_ID}" =~ ^i-[0-9a-f]+$ ]] || fail "ID del bastion inválido."

log_wait() { echo -e "${bold}… $*${reset}"; }

log_wait "Esperando a que la instancia esté 'running'..."
aws ec2 wait instance-running --instance-ids "${INSTANCE_ID}" --region "${REGION}"

[[ "$(verify_bastion_association)" == running ]] || fail "Asociación del bastion no acreditada."

# Obtain the public host key over the authenticated AWS API before opening SSH.
if [[ -z "${KNOWN_HOSTS_FILE}" ]]; then
  KNOWN_HOSTS_DIR="$(mktemp -d "$(cd /tmp && pwd -P)/atlas-bastion.XXXXXXXX")"
  KNOWN_HOSTS_FILE="${KNOWN_HOSTS_DIR}/known_hosts"
  trap 'rm -f -- "${KNOWN_HOSTS_FILE}"; rmdir -- "${KNOWN_HOSTS_DIR}"' EXIT
  (umask 077; python3 -I -S -B "${SCRIPT_DIR}/bastion_host_key.py" \
    --region "${REGION}" --instance-id "${INSTANCE_ID}" > "${KNOWN_HOSTS_FILE}") \
    || fail "No se pudo verificar la clave pública del bastion por Session Manager."
fi
SSH_ALIAS="$(python3 -I -S -B "${SCRIPT_DIR}/private_vector_access.py" host-key \
  --known-hosts "${KNOWN_HOSTS_FILE}" --instance-id "${INSTANCE_ID}")" \
  || fail "La identidad SSH no está acreditada; no se envían credenciales."
SSH_OPTS=(-F /dev/null -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o HostKeyAlgorithms=ssh-ed25519 \
  -o "UserKnownHostsFile=${KNOWN_HOSTS_FILE}" -o GlobalKnownHostsFile=/dev/null \
  -o "HostKeyAlias=${SSH_ALIAS}" -o IdentitiesOnly=yes -o IdentityAgent=none \
  -o ForwardAgent=no -o BatchMode=yes -o ConnectTimeout=10 -i "${KEY_FILE}"
  -o "ProxyCommand=aws ssm start-session --region ${REGION} --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p")

# ── 5. Esperar SSH disponible ──────────────────────────────────────────────
step "Esperando SSH por Session Manager en ${INSTANCE_ID}"

for i in $(seq 1 30); do
  if ssh "${SSH_OPTS[@]}" -o BatchMode=yes "${SSH_USER}@${INSTANCE_ID}" "true" 2>/dev/null; then
    ok "SSH disponible"
    break
  fi
  [[ "${i}" == "30" ]] && fail "SSH por Session Manager no respondió. Comprueba que el agente esté Online, y los permisos para AWS-StartSSHSession y la vockey."
  echo -n "."
  sleep 10
done

# Preserve any prior checkout/state before sending the reference profile.
ssh "${SSH_OPTS[@]}" "${SSH_USER}@${INSTANCE_ID}" 'bash -s' <<'FRESH_BASTION_CHECK'
set -euo pipefail
if [[ -e "${HOME}/playas" || -L "${HOME}/playas" ]]; then
  echo "El checkout de despliegue ya existe; resguárdelo y muévalo manualmente antes de continuar." >&2
  exit 1
fi
FRESH_BASTION_CHECK

# ── 6. Cerrar la comprobación de acceso administrativo ─────────────────
step "Bastion acreditado y checkout remoto disponible"
ok "Gold y la semilla se obtienen del commit fijado."

# ── 7. Bootstrap remoto: instalar dependencias y desplegar ────────────────
step "Ejecutando bootstrap y despliegue remoto en la EC2 (esto tarda varios minutos)"

DEPLOY_BRANCH_SSH="$(corpus_release_shell_quote "${DEPLOY_BRANCH}")"
# The credential is a validated literal sent only over the authenticated SSH stream.
# It is neither an SSH command argument nor a file on the bastion.
{
  printf 'set +x\nATLAS_OPENAI_KEY=%s\n' "${DEPLOY_OPENAI_KEY}"
  cat <<'REMOTE_SCRIPT'
set -euo pipefail
export TF_VAR_bastion_security_group_id AWS_REGION
export AWS_PAGER="" AWS_CLI_AUTO_PROMPT=off GIT_TERMINAL_PROMPT=0
if [[ -e "${HOME}/playas" || -L "${HOME}/playas" ]]; then
  echo "El checkout de despliegue ya existe; resguárdelo y muévalo manualmente antes de continuar." >&2
  exit 1
fi
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE=a

bold='\033[1m'; green='\033[0;32m'; reset='\033[0m'
STEP=0; TOTAL=12
step() {
  STEP=$((STEP+1))
  echo ""
  echo -e "${bold}════════════════════════════════════════════════════${reset}"
  echo -e "${bold}▶ [EC2 ${STEP}/${TOTAL}] $*${reset}"
  echo -e "${bold}════════════════════════════════════════════════════${reset}"
}
ok() { echo -e "${green}✓ $*${reset}"; }

APT_ENV=(sudo DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a)

step "Actualizando paquetes del sistema"
"${APT_ENV[@]}" apt-get update -y
"${APT_ENV[@]}" apt-get upgrade -y

step "Instalando Git y Python para comprobar el paquete Gold"
"${APT_ENV[@]}" apt-get install -y git python3
ok "$(git --version); $(python3 --version)"

step "Instalando Docker y agregando ubuntu al grupo docker"
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
sudo systemctl enable --now docker
ok "docker $(docker --version)"

step "Instalando AWS CLI v2"
if ! command -v aws >/dev/null 2>&1; then
  "${APT_ENV[@]}" apt-get install -y unzip
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
  (cd /tmp && unzip -q awscliv2.zip && sudo ./aws/install)
fi
ok "$(aws --version)"

step "Instalando Terraform"
wget -qO - https://apt.releases.hashicorp.com/gpg | sudo gpg --batch --yes --no-tty --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(lsb_release -cs) main" \
  | sudo tee /etc/apt/sources.list.d/hashicorp.list >/dev/null
"${APT_ENV[@]}" apt-get update -y
"${APT_ENV[@]}" apt-get install -y terraform
ok "$(terraform -version | head -1)"

step "Instalando uv"
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="${HOME}/.local/bin:${PATH}"
ok "$(uv --version)"

step "Instalando Session Manager Plugin"
curl -fsSL "https://s3.amazonaws.com/session-manager-downloads/plugin/latest/ubuntu_64bit/session-manager-plugin.deb" -o /tmp/session-manager-plugin.deb
sudo dpkg -i /tmp/session-manager-plugin.deb
ok "session-manager-plugin instalado"

step "Clonando el repositorio"
git clone --branch "${DEPLOY_BRANCH}" --single-branch "${REPO_URL}" ~/playas
cd ~/playas
git checkout --detach "${DEPLOY_COMMIT}"
[[ "$(git rev-parse HEAD)" == "${DEPLOY_COMMIT}" ]] || {
  echo "El checkout remoto no coincide con el commit aprobado de ${DEPLOY_BRANCH}." >&2
  exit 1
}
ok "Repositorio clonado y fijado en ~/playas (${DEPLOY_COMMIT})"

if [[ "${BOOTSTRAP_ONLY:-0}" == "1" ]]; then
  echo ""
  echo -e "${bold}BOOTSTRAP_ONLY=1: deteniendo antes de los despliegues de Terraform (pasos 9-12).${reset}"
  exit 0
fi

step "Instalando el perfil de referencias de ECS"
TFVARS="${HOME}/playas/rag/infrastructure/terraform.tfvars"
if [[ "${ACADEMY_AUTO}" == "1" ]]; then
  printf '%s' "${ATLAS_OPENAI_KEY}" | python3 -I -S -B ./scripts/ecs_secret_refs.py academy-init "${TFVARS}" \
    --region "${AWS_REGION}" --account "${EXPECTED_ACCOUNT}" --instance-id "${EXPECTED_INSTANCE}"
else
  python3 -I -S -B ./scripts/ecs_secret_refs.py install "${TFVARS}" --region "${AWS_REGION}"
fi
unset ATLAS_OPENAI_KEY
unset ECS_REFERENCES_B64
ECS_REFERENCE_ACCOUNT="$(python3 -I -S -B ./scripts/ecs_secret_refs.py check "${TFVARS}" --region "${AWS_REGION}")"
ACCOUNT_ID="$(aws sts get-caller-identity --region "${AWS_REGION}" --query Account --output text)"
[[ "${ACCOUNT_ID}" == "${ECS_REFERENCE_ACCOUNT}" && "${ACCOUNT_ID}" == "${EXPECTED_ACCOUNT}" ]] || {
  echo "La cuenta del bastion no coincide con las referencias ECS." >&2
  exit 1
}

step "Desplegando infraestructura vectorial - README paso 1 (ChromaDB + Ollama)"
ATLAS_FULL_DEPLOY=1 ./vector-infraestructura/scripts/deploy.sh --auto-approve

step "Desplegando aplicación RAG en ECS Fargate - README paso 2"
cd ~/playas
# El plugin de ECS Exec puede leer stdin. Reservar el heredoc para bash -s.
sg docker -c "./rag/infrastructure/scripts/deploy.sh --new" </dev/null


REMOTE_SCRIPT
} | ssh "${SSH_OPTS[@]}" "${SSH_USER}@${INSTANCE_ID}" "REPO_URL='${REPO_URL}' DEPLOY_BRANCH=${DEPLOY_BRANCH_SSH} DEPLOY_COMMIT='${DEPLOY_COMMIT}' BOOTSTRAP_ONLY='${BOOTSTRAP_ONLY}' ACADEMY_AUTO='${ACADEMY_AUTO}' EXPECTED_ACCOUNT='${ECS_REFERENCE_ACCOUNT}' EXPECTED_INSTANCE='${INSTANCE_ID}' ECS_REFERENCES_B64='${ECS_REFERENCES_B64}' TF_VAR_bastion_security_group_id='${SG_ID}' AWS_REGION='${REGION}' bash -s"
unset DEPLOY_OPENAI_KEY

echo ""
step "Resumen"
ok "Bastion EC2 por Session Manager: ${INSTANCE_ID}"
ok "Para administrar el bastion, usa Session Manager desde la consola de Academy."
