variable "project" {
  description = "Nombre del proyecto, usado en nombres y tags de recursos"
  type        = string
  default     = "rag-playas"

  validation {
    condition     = var.project == "rag-playas"
    error_message = "El perfil privado actual solo admite project = rag-playas; otro proyecto requiere un plan separado."
  }
}

variable "environment" {
  description = "Entorno de despliegue"
  type        = string
  default     = "prod"

  validation {
    condition     = var.environment == "prod"
    error_message = "El perfil privado actual solo admite environment = prod; otro entorno requiere un plan separado."
  }
}

variable "key_pair_name" {
  description = "Nombre del key pair de AWS existente para acceso SSH"
  type        = string
  default     = "vockey"
}

variable "chromadb_ami_id" {
  description = "AMI ya utilizada por ChromaDB para una migración sin reemplazo; null conserva selección latest"
  type        = string
  default     = null

  validation {
    condition     = var.chromadb_ami_id == null ? true : can(regex("^ami-([0-9a-f]{8}|[0-9a-f]{17})$", var.chromadb_ami_id))
    error_message = "chromadb_ami_id debe ser null o un ID de AMI válido."
  }
}

variable "ollama_ami_id" {
  description = "AMI ya utilizada por Ollama para una migración sin reemplazo; null conserva selección latest"
  type        = string
  default     = null

  validation {
    condition     = var.ollama_ami_id == null ? true : can(regex("^ami-([0-9a-f]{8}|[0-9a-f]{17})$", var.ollama_ami_id))
    error_message = "ollama_ami_id debe ser null o un ID de AMI válido."
  }
}

variable "bastion_security_group_id" {
  description = "Grupo realmente asociado al bastion acreditado, en la VPC por defecto"
  type        = string

  validation {
    condition     = can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", var.bastion_security_group_id))
    error_message = "Indica un ID de grupo de seguridad del bastion válido."
  }
}
