#!/usr/bin/env bash
# Crea una EC2 "bastion" y despliega ATLAS completo desde ella siguiendo las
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
#   - AWS CLI configurado (usa las credenciales de sesión del Learner Lab)
#   - Git y Python >= 3.11; rama elegida limpia y HEAD publicado antes de modificar AWS
#   - Key pair "vockey" ya creado en EC2 y el archivo vockey.pem disponible localmente
#   - Referencias de ECS en rag/infrastructure/terraform.tfvars salvo BOOTSTRAP_ONLY=1
#
# Uso:
#   DEPLOY_BRANCH=corpus ./scripts/deploy_bastion_ec2.sh
#   DEPLOY_BRANCH es obligatorio: main o corpus, según la rama local.
#
# Variables opcionales:
#   KEY_FILE   Ruta al .pem (default: ~/vockey.pem)
#   AWS_REGION Región AWS (default: us-east-1)
#   ADMIN_SSH_CIDR Origen administrativo IPv4/32 confirmado (obligatorio)
#   KNOWN_HOSTS_FILE Claves públicas acreditadas; nunca la clave privada
set -euo pipefail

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
KEY_FILE="${KEY_FILE:-${HOME}/vockey.pem}"
REGION="${AWS_REGION:-us-east-1}"
# LabRole es el rol preexistente en AWS Academy (ver rag/infrastructure/iam.tf);
# LabInstanceProfile es el instance profile estándar que lo expone a las EC2.
IAM_INSTANCE_PROFILE="LabInstanceProfile"
REPO_URL="https://github.com/jpospinalo/playas.git"
SSH_USER="ubuntu"
ADMIN_SSH_CIDR="${ADMIN_SSH_CIDR:-}"
KNOWN_HOSTS_FILE="${KNOWN_HOSTS_FILE:-}"
SSH_OPTS=()
BOOTSTRAP_ONLY="${BOOTSTRAP_ONLY:-0}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-}"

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
ADMIN_SSH_CIDR="$(python3 -I -S -B "${SCRIPT_DIR}/private_vector_access.py" admin-cidr \
  --cidr "${ADMIN_SSH_CIDR}")" || fail "Define ADMIN_SSH_CIDR con tu origen administrativo IPv4/32 confirmado."
[[ "${BOOTSTRAP_ONLY}" == "0" || "${BOOTSTRAP_ONLY}" == "1" ]] || fail "BOOTSTRAP_ONLY debe ser 0 o 1."

# Both checks precede the first AWS operation. Ignored local credentials do
# not select code; only a clean, published commit of the selected branch can be deployed.
DEPLOY_COMMIT="$(corpus_release_published_head "${REPO_DIR}" "${REPO_URL}" "${DEPLOY_BRANCH}")" \
  || fail "Define DEPLOY_BRANCH como main o corpus y usa una copia local limpia y publicada de esa rama."
corpus_release_check_local "${REPO_DIR}" || fail "El respaldo Gold fijado no pasó la comprobación local."
if [[ "${BOOTSTRAP_ONLY}" == "0" && ! -s "${REPO_DIR}/data/seed_users.sql" ]]; then
  fail "Falta la semilla versionada de las cuentas de prueba."
fi
ok "Código de ${DEPLOY_BRANCH} fijado: ${DEPLOY_COMMIT}; respaldo ${CORPUS_RELEASE_PACKAGE}"

[[ -f "${KEY_FILE}" ]] || fail "No se encontró el key pair local en ${KEY_FILE} (usa KEY_FILE=/ruta/vockey.pem)."
chmod 400 "${KEY_FILE}"

ECS_REFERENCES_B64=""
if [[ "${BOOTSTRAP_ONLY}" == "0" ]]; then
  ECS_TFVARS="${REPO_DIR}/rag/infrastructure/terraform.tfvars"
  private_vector_tf_profile "${ECS_TFVARS}" "${REGION}" || fail "Perfil de ECS inválido."
  ECS_CONFIG="$(python3 -I -S -B "${SCRIPT_DIR}/ecs_secret_refs.py" pack "${ECS_TFVARS}" --region "${REGION}")" \
    || fail "Completa las referencias de ECS en el terraform.tfvars concreto."
  IFS=' ' read -r ECS_REFERENCE_ACCOUNT ECS_REFERENCES_B64 <<< "${ECS_CONFIG}"
  [[ "${ECS_REFERENCE_ACCOUNT}" =~ ^[0-9]{12}$ && "${ECS_REFERENCES_B64}" =~ ^[A-Za-z0-9+/=]+$ ]] \
    || fail "La proyección de referencias ECS no es válida."
  ACCOUNT_ID="$(aws sts get-caller-identity --region "${REGION}" --query Account --output text)"
  [[ "${ACCOUNT_ID}" == "${ECS_REFERENCE_ACCOUNT}" ]] || fail "La cuenta AWS no coincide con las referencias ECS."
fi
ok "Prerrequisitos verificados"

# ── 2. Security group SSH ──────────────────────────────────────────────────
step "Buscando/creando security group para SSH"

VPC_ID=$(aws ec2 describe-vpcs --filters "Name=isDefault,Values=true" \
  --query 'Vpcs[0].VpcId' --output text --region "${REGION}")
[[ "${VPC_ID}" != "None" ]] || fail "No se encontró una VPC por defecto en ${REGION}."

SG_ID=$(aws ec2 describe-security-groups \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${INSTANCE_NAME}-sg" \
  --query 'SecurityGroups[0].GroupId' --output text --region "${REGION}")

# Discover and validate an existing bastion before changing shared SSH rules.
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
if d[0]["state"] not in ("pending","running"):
    raise SystemExit("El bastion existente debe estar encendido; no se crea otro ni se cambian reglas.")
' "${VPC_ID}" "${SG_ID}"
}
if [[ -n "${INSTANCE_ID}" && "${INSTANCE_ID}" != None ]]; then
  verify_bastion_association || fail "Asociación/estado del bastion no acreditados."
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

if [[ -z "${SG_ID}" || "${SG_ID}" == "None" ]]; then
  SG_ID=$(aws ec2 create-security-group \
    --group-name "${INSTANCE_NAME}-sg" \
    --description "SSH para bastion de despliegue de ${PROJECT}" \
    --vpc-id "${VPC_ID}" \
    --query 'GroupId' --output text --region "${REGION}")
  ok "Security group creado: ${SG_ID}"
else
  ok "Security group existente reutilizado: ${SG_ID}"
fi
[[ "${SG_ID}" =~ ^sg-[0-9a-f]+$ ]] || fail "ID del grupo bastion inválido."

# Only isolated SSH/CIDR rules can be reconciled here. Mixed/all-traffic rules
# require diagnosis; never remove unrelated permissions as a side effect.
bastion_ssh_policy() {
  aws ec2 describe-security-group-rules --filters "Name=group-id,Values=${SG_ID}" \
    --region "${REGION}" --output json | python3 -I -S -B -c '
import json,re,sys
d=json.load(sys.stdin); cidr=sys.argv[1]; present=False; old=[]
for r in d["SecurityGroupRules"]:
    if r.get("IsEgress"): continue
    if r.get("IpProtocol")!="tcp" or r.get("FromPort")!=22 or r.get("ToPort")!=22:
        raise SystemExit("El grupo bastion tiene reglas no acotadas a SSH22; requiere diagnóstico.")
    if not (r.get("CidrIpv4") or r.get("CidrIpv6")):
        raise SystemExit("El grupo bastion tiene un origen SSH no previsto; requiere diagnóstico.")
    rid=r.get("SecurityGroupRuleId", "")
    if not re.fullmatch(r"sgr-[0-9a-f]+",rid): raise SystemExit("Identidad de regla inválida")
    if r.get("CidrIpv4")==cidr: present=True
    else: old.append(rid)
print("present" if present else "missing")
for rid in old: print(rid)
' "${ADMIN_SSH_CIDR}"
}
SSH_POLICY="$(bastion_ssh_policy)" || fail "No se pudo acreditar la política SSH existente."
if [[ "${SSH_POLICY%%$'\n'*}" == missing ]]; then
  aws ec2 authorize-security-group-ingress --group-id "${SG_ID}" --protocol tcp \
    --port 22 --cidr "${ADMIN_SSH_CIDR}" --region "${REGION}" >/dev/null
fi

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

log_wait() { echo -e "${bold}… $*${reset}"; }

log_wait "Esperando a que la instancia esté 'running'..."
aws ec2 wait instance-running --instance-ids "${INSTANCE_ID}" --region "${REGION}"

PUBLIC_IP=$(aws ec2 describe-instances --instance-ids "${INSTANCE_ID}" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text --region "${REGION}")
ok "Instancia running — IP pública: ${PUBLIC_IP}"

verify_bastion_association || fail "Asociación del bastion no acreditada."

# A fresh host can be provisioned without a pin, but never contacted or given
# credentials. Rerun with its independently confirmed public key after this gate.
[[ -n "${KNOWN_HOSTS_FILE}" ]] || fail "Bastion ${INSTANCE_ID} (${PUBLIC_IP}) preparado. Acredita su clave pública y reejecuta con KNOWN_HOSTS_FILE; no se inició SSH ni se transfirieron secretos."
SSH_ALIAS="$(python3 -I -S -B "${SCRIPT_DIR}/private_vector_access.py" host-key \
  --known-hosts "${KNOWN_HOSTS_FILE}" --host "${PUBLIC_IP}" --instance-id "${INSTANCE_ID}")" \
  || fail "La identidad SSH no está acreditada; no se envían credenciales."
SSH_OPTS=(-F /dev/null -o StrictHostKeyChecking=yes -o UpdateHostKeys=no \
  -o "UserKnownHostsFile=${KNOWN_HOSTS_FILE}" -o GlobalKnownHostsFile=/dev/null \
  -o "HostKeyAlias=${SSH_ALIAS}" -o IdentitiesOnly=yes -o IdentityAgent=none \
  -o ForwardAgent=no -o BatchMode=yes -o ConnectTimeout=10 -i "${KEY_FILE}")

# ── 5. Esperar SSH disponible ──────────────────────────────────────────────
step "Esperando a que SSH esté disponible en ${PUBLIC_IP}"

for i in $(seq 1 30); do
  if ssh "${SSH_OPTS[@]}" -o BatchMode=yes "${SSH_USER}@${PUBLIC_IP}" "true" 2>/dev/null; then
    ok "SSH disponible"
    break
  fi
  [[ "${i}" == "30" ]] && fail "SSH no respondió tras 5 minutos."
  echo -n "."
  sleep 10
done

# Confirm that the current encrypted connection really originates at the
# approved address before withdrawing the old SSH rule; then recheck access.
SSH_PEER="$(ssh "${SSH_OPTS[@]}" "${SSH_USER}@${PUBLIC_IP}" 'printf "%s\n" "${SSH_CONNECTION%% *}"')" \
  || fail "No se pudo acreditar el origen administrativo de la conexión."
python3 -I -S -B -c 'import ipaddress,sys; assert ipaddress.ip_address(sys.argv[1]) in ipaddress.ip_network(sys.argv[2],strict=True)' \
  "${SSH_PEER}" "${ADMIN_SSH_CIDR}" || fail "ADMIN_SSH_CIDR no corresponde al origen de esta conexión; no se retiran reglas."
OLD_SSH_RULE_IDS="$(printf '%s\n' "${SSH_POLICY}" | sed -n '2,$p')"
while IFS= read -r rule_id; do
  [[ -n "${rule_id}" ]] || continue
  aws ec2 revoke-security-group-ingress --group-id "${SG_ID}" \
    --security-group-rule-ids "${rule_id}" --region "${REGION}" >/dev/null
done <<< "${OLD_SSH_RULE_IDS}"
[[ "$(bastion_ssh_policy)" == present ]] || fail "La restricción SSH no quedó acreditada."
ssh "${SSH_OPTS[@]}" "${SSH_USER}@${PUBLIC_IP}" true \
  || fail "El acceso administrativo restringido no responde; no se continúa."

# Preserve any prior checkout/state before sending the reference profile.
ssh "${SSH_OPTS[@]}" "${SSH_USER}@${PUBLIC_IP}" 'bash -s' <<'FRESH_BASTION_CHECK'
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

ssh "${SSH_OPTS[@]}" "${SSH_USER}@${PUBLIC_IP}" "REPO_URL='${REPO_URL}' DEPLOY_BRANCH='${DEPLOY_BRANCH}' DEPLOY_COMMIT='${DEPLOY_COMMIT}' BOOTSTRAP_ONLY='${BOOTSTRAP_ONLY}' ECS_REFERENCES_B64='${ECS_REFERENCES_B64}' TF_VAR_bastion_security_group_id='${SG_ID}' AWS_REGION='${REGION}' bash -s" <<'REMOTE_SCRIPT'
set -euo pipefail
export TF_VAR_bastion_security_group_id AWS_REGION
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
python3 -I -S -B ./scripts/ecs_secret_refs.py install "${TFVARS}" --region "${AWS_REGION}"
unset ECS_REFERENCES_B64
ECS_REFERENCE_ACCOUNT="$(python3 -I -S -B ./scripts/ecs_secret_refs.py check "${TFVARS}" --region "${AWS_REGION}")"
ACCOUNT_ID="$(aws sts get-caller-identity --region "${AWS_REGION}" --query Account --output text)"
[[ "${ACCOUNT_ID}" == "${ECS_REFERENCE_ACCOUNT}" ]] || {
  echo "La cuenta del bastion no coincide con las referencias ECS." >&2
  exit 1
}

step "Desplegando infraestructura vectorial - README paso 1 (ChromaDB + Ollama)"
./vector-infraestructura/scripts/deploy.sh --auto-approve

step "Desplegando aplicación RAG en ECS Fargate - README paso 2"
cd ~/playas
# El plugin de ECS Exec puede leer stdin. Reservar el heredoc para bash -s.
sg docker -c "./rag/infrastructure/scripts/deploy.sh --auto-approve" </dev/null

step "Verificando Atlas por el balanceador"
cd ~/playas/rag/infrastructure
ALB_URL=$(terraform output -raw alb_url)
deadline=$((SECONDS + 600))
ready=0
while (( SECONDS < deadline )); do
  if backend_code=$(curl -q -fsS -o /dev/null -w '%{http_code}' --max-time 5 "${ALB_URL%/}/api/ready") &&
     [[ "${backend_code}" == 200 ]] &&
     frontend_code=$(curl -q -fsS -o /dev/null -w '%{http_code}' --max-time 5 "${ALB_URL%/}/") &&
     [[ "${frontend_code}" == 200 ]]; then
    ready=1
    break
  fi
  sleep 10
done
if [[ "${ready}" != "1" ]]; then
  echo "Atlas no quedó disponible por el balanceador en 600 segundos: ${ALB_URL}" >&2
  exit 1
fi
ok "URL de la aplicación: ${ALB_URL}"
REMOTE_SCRIPT

echo ""
step "Resumen"
ok "Bastion EC2: ${INSTANCE_ID} (${PUBLIC_IP})"
ok "Para conectar, conserva KEY_FILE, KNOWN_HOSTS_FILE y el alias acreditado ${SSH_ALIAS}; consulta la guía de acceso SSH estricto."
