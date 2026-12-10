# ── General ───────────────────────────────────────────────────────────────────

variable "aws_region" {
  description = "Región de AWS"
  type        = string
  default     = "us-east-1"

  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "Este despliegue está acreditado únicamente en us-east-1."
  }
}

variable "project" {
  description = "Nombre del proyecto"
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

# ── Imágenes Docker ───────────────────────────────────────────────────────────

variable "backend_image_tag" {
  description = "Tag de la imagen del backend en ECR"
  type        = string
  default     = "latest"
}

variable "backend_image_digest" {
  description = "Digest de la imagen del backend en ECR, obligatorio al planificar su tarea ECS"
  type        = string
  default     = null

  validation {
    condition     = var.backend_image_digest == null ? true : can(regex("^sha256:[0-9a-f]{64}$", var.backend_image_digest))
    error_message = "backend_image_digest debe ser null o un digest sha256 válido."
  }
}

variable "postgres_image_digest" {
  description = "Digest efectivo del mismo PostgreSQL para una migración sin cambiar el artefacto"
  type        = string
  default     = null

  validation {
    condition     = var.postgres_image_digest == null ? true : can(regex("^sha256:[0-9a-f]{64}$", var.postgres_image_digest))
    error_message = "postgres_image_digest debe ser null o un digest sha256 válido."
  }
}

variable "frontend_image_tag" {
  description = "Tag de la imagen del frontend en ECR"
  type        = string
  default     = "latest"
}

variable "frontend_image_digest" {
  description = "Digest de la imagen del frontend en ECR, obligatorio al planificar su tarea ECS"
  type        = string
  default     = null

  validation {
    condition     = var.frontend_image_digest == null ? true : can(regex("^sha256:[0-9a-f]{64}$", var.frontend_image_digest))
    error_message = "frontend_image_digest debe ser null o un digest sha256 válido."
  }
}

# ── Referencias de secretos ECS ─────────────────────────────────────────────────────────────

variable "backend_execution_role_arn" {
  description = "ARN del rol de ejecución del backend. LabRole requiere declarar la cuenta Academy."
  type        = string
  default     = null
}

variable "academy_lab_account_id" {
  description = "ID de la cuenta Academy acreditada para usar LabRole como rol de ejecución del backend"
  type        = string
  default     = null

  validation {
    condition     = var.academy_lab_account_id == null || can(regex("^[0-9]{12}$", var.academy_lab_account_id))
    error_message = "academy_lab_account_id debe ser null o un ID de cuenta de 12 dígitos."
  }
}

variable "postgres_secret_arn" {
  description = "ARN base del secreto JSON de PostgreSQL"
  type        = string
  default     = null
}

variable "postgres_secret_version_id" {
  description = "Versión exacta del secreto que comparten los dos contenedores"
  type        = string
  default     = null
}

variable "jwt_secret_arn" {
  description = "ARN base del secreto JWT"
  type        = string
  default     = null
}

variable "openai_api_key_secret_arn" {
  description = "ARN base de la clave de OpenAI, opcional"
  type        = string
  default     = null
}

variable "openrouter_api_key_secret_arn" {
  description = "ARN base de la clave de OpenRouter, opcional"
  type        = string
  default     = null
}

variable "google_api_key_secret_arn" {
  description = "ARN base de la clave de Google, opcional"
  type        = string
  default     = null
}

# ── Autenticación JWT ─────────────────────────────────────────────────────────

variable "jwt_algorithm" {
  description = "Algoritmo JWT"
  type        = string
  default     = "HS256"
}

variable "jwt_expire_minutes" {
  description = "Vigencia de cada JWT en minutos; el frontend lo renueva mientras la sesión siga abierta"
  type        = number
  default     = 60
}

variable "jwt_session_max_minutes" {
  description = "Tope absoluto de una sesión de usuario desde el login, en minutos; después ya no se renueva"
  type        = number
  default     = 10080
}

# ── LLM ──────────────────────────────────────────────────────────────────────

variable "openai_model" {
  description = "Modelo de OpenAI; null usa el valor por defecto del backend"
  type        = string
  default     = null
}

variable "openrouter_model" {
  description = "Modelo de OpenRouter; null usa el valor por defecto del backend"
  type        = string
  default     = null
}

variable "gemini_model" {
  description = "Modelo de Gemini; null usa el valor por defecto del backend"
  type        = string
  default     = null
}

# ── ChromaDB ──────────────────────────────────────────────────────────────────

variable "backend_vector_client_sg_id" {
  description = "Grupo de acceso vectorial creado por vector-infraestructura, añadido solo a app"
  type        = string

  validation {
    condition     = can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", var.backend_vector_client_sg_id))
    error_message = "Indica el ID válido del grupo de acceso vectorial del backend."
  }
}

variable "chroma_host" {
  description = "Host del servidor ChromaDB"
  type        = string
}

variable "chroma_port" {
  description = "Puerto de ChromaDB"
  type        = number
  default     = 8000
}

variable "chroma_collection" {
  description = "Colección de la entrega Gold A; el deploy la verifica antes de aplicar ECS"
  type        = string
  default     = "rag_playas_gold_a_cc7bf44b54a9"
}

# ── Ollama ────────────────────────────────────────────────────────────────────

variable "ollama_base_url" {
  description = "URL base del servidor Ollama"
  type        = string
}

variable "ollama_embedding_model" {
  description = "Modelo de embeddings en Ollama"
  type        = string
  default     = "embeddinggemma:latest"
}

# ── Enriquecimiento ───────────────────────────────────────────────────────────

variable "query_enrichment_enabled" {
  description = "Activar enriquecimiento de consultas"
  type        = bool
  default     = true
}

variable "legal_resolution_enabled" {
  description = "Habilitar la resolución documental con la procedencia de Gold A"
  type        = bool
  default     = false
}

# ── Autenticación ─────────────────────────────────────────────────────────────

variable "register_enabled" {
  description = "Permitir registro público de usuarios en /api/auth/register"
  type        = bool
  default     = false
}

# ── S3 ────────────────────────────────────────────────────────────────────────

variable "s3_bucket_name" {
  description = "Nombre del bucket S3 del pipeline de datos"
  type        = string
  default     = ""
}
