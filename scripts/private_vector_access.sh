#!/usr/bin/env bash
# Inert when sourced. AWS entrypoints only; application/local config is unchanged.

private_vector_profile() {
  local repo="$1" region="$2" profile
  shift 2
  profile="$(python3 -I -S -B "${repo}/scripts/private_vector_access.py" context \
    --region "${region}" --format tsv "$@")" || return 1
  IFS=$'\t' read -r VECTOR_BASTION_ID VECTOR_BASTION_SG_ID VECTOR_VPC_ID \
    VECTOR_CHROMA_PRIVATE_IP VECTOR_OLLAMA_PRIVATE_IP VECTOR_CLIENT_SG_ID \
    VECTOR_ACCOUNT_ID <<< "${profile}"
  [[ -n "${VECTOR_ACCOUNT_ID}" && "${VECTOR_BASTION_ID}" == i-* && \
     "${VECTOR_BASTION_SG_ID}" == sg-* && "${VECTOR_VPC_ID}" == vpc-* ]] || {
    echo "Perfil privado incompleto; no se continúa." >&2
    return 1
  }
}

private_vector_require_region() {
  [[ "$1" == us-east-1 ]] || {
    echo "Este despliegue solo admite us-east-1; no se modifican recursos." >&2
    return 1
  }
}

private_vector_tf_profile() {
  local file="$1" region="$2" project=rag-playas environment=prod tf_region=us-east-1 extra
  # These managed entrypoints use one concrete tfvars file. Do not silently
  # merge unreviewed automatic/CLI overrides into a different deployment.
  for extra in "$(dirname "${file}")/terraform.tfvars.json" \
    "$(dirname "${file}")/"*.auto.tfvars "$(dirname "${file}")/"*.auto.tfvars.json; do
    [[ ! -e "${extra}" ]] || {
      echo "Variables Terraform automáticas no admitidas por este lanzador; usa el perfil concreto revisado." >&2
      return 1
    }
  done
  [[ -z "${TF_CLI_ARGS:-}${TF_CLI_ARGS_apply:-}${TF_CLI_ARGS_init:-}" ]] || {
    echo "El lanzador administrado no admite argumentos Terraform implícitos." >&2
    return 1
  }
  if [[ -f "${file}" ]]; then
    project="$(corpus_release_tfvar "${file}" project rag-playas)" || return 1
    environment="$(corpus_release_tfvar "${file}" environment prod)" || return 1
    tf_region="$(corpus_release_tfvar "${file}" aws_region us-east-1)" || return 1
  fi
  [[ "${project}" == rag-playas && "${environment}" == prod && "${tf_region}" == "${region}" && \
     "${TF_VAR_project-rag-playas}" == rag-playas && "${TF_VAR_environment-prod}" == prod && \
     "${TF_VAR_aws_region-us-east-1}" == "${region}" ]] || {
    echo "Perfil Terraform ajeno a rag-playas/prod/us-east-1; no se contactan servicios ni se modifican recursos." >&2
    return 1
  }
}
