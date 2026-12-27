#!/usr/bin/env bash
# Apply only the reviewed plan. Its JSON can contain sensitive data.
terraform_deploy_environment() {
  local variable
  for variable in TF_CLI_ARGS TF_CLI_ARGS_plan TF_CLI_ARGS_show TF_CLI_ARGS_apply TF_WORKSPACE TF_DATA_DIR; do
    if [[ -n "${!variable:-}" ]]; then
      echo "Configuración implícita de Terraform no admitida: ${variable}." >&2
      return 1
    fi
  done
}

terraform_apply_reviewed() {
  local directory="$1" mode="$2" plan="$3" reviewer
  shift 3
  terraform_deploy_environment || return 1
  reviewer="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/review_deploy_plan.py" || return 1
  (umask 077; terraform -chdir="${directory}" plan -input=false -out="${plan}" "$@") || return 1
  terraform -chdir="${directory}" show -json "${plan}" \
    | python3 -I -S -B "${reviewer}" "${mode}" || return 1
  terraform -chdir="${directory}" apply -input=false "${plan}"
}
