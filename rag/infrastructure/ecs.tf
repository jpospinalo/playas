# ── Cluster ───────────────────────────────────────────────────────────────────

resource "aws_ecs_cluster" "main" {
  name = local.name_prefix

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]
}

# ── CloudWatch Log Groups ─────────────────────────────────────────────────────

resource "aws_cloudwatch_log_group" "app" {
  name              = "/ecs/${local.name_prefix}-app"
  retention_in_days = 14
}

resource "aws_cloudwatch_log_group" "frontend" {
  name              = "/ecs/${local.name_prefix}-frontend"
  retention_in_days = 14
}

# ── Task Definition: App (backend + postgres sidecar) ────────────────────────
# Postgres corre como sidecar en la misma tarea; se comunican por localhost.

locals {
  llm_model_overrides = [
    for name, model in {
      OPENAI_MODEL     = var.openai_model
      OPENROUTER_MODEL = var.openrouter_model
      GEMINI_MODEL     = var.gemini_model
    } : { name = name, value = model } if model != null
  ]

  llm_secret_refs = {
    for name, arn in {
      OPENAI_API_KEY     = var.openai_api_key_secret_arn
      OPENROUTER_API_KEY = var.openrouter_api_key_secret_arn
      GOOGLE_API_KEY     = var.google_api_key_secret_arn
    } : name => arn if arn != null
  }

  task_secret_arns = [for arn in concat([var.postgres_secret_arn, var.jwt_secret_arn], values(local.llm_secret_refs)) : arn if arn != null]

  # Ambos contenedores reciben campos distintos de la misma versión de PostgreSQL.
  postgres_secret_fields = var.postgres_secret_arn == null || var.postgres_secret_version_id == null ? {} : {
    POSTGRES_PASSWORD = "${var.postgres_secret_arn}:POSTGRES_PASSWORD::${var.postgres_secret_version_id}"
    DATABASE_URL      = "${var.postgres_secret_arn}:DATABASE_URL::${var.postgres_secret_version_id}"
  }

  backend_secret_refs = merge(
    { for name, reference in local.postgres_secret_fields : name => reference if name == "DATABASE_URL" },
    var.jwt_secret_arn == null ? {} : { JWT_SECRET_KEY = var.jwt_secret_arn },
    local.llm_secret_refs,
  )

  corpus_release_suffix = trimprefix(var.chroma_collection, "rag_playas_gold_a_")
  corpus_release        = jsondecode(file("${path.module}/../../data/chroma-releases/gold-a-${local.corpus_release_suffix}/manifest.json"))

  legal_resolution_environment = var.legal_resolution_enabled ? [
    { name = "LEGAL_RESOLUTION_PROVENANCE_PATH", value = "/app/rag/PROCEDENCIA_GOLD_A.json" },
    {
      name  = "LEGAL_RESOLUTION_PROVENANCE_SHA256"
      value = local.corpus_release.files["PROCEDENCIA_GOLD_A.json"].sha256
    }
  ] : []
}

resource "aws_ecs_task_definition" "app" {
  depends_on = [data.aws_vpc_security_group_rules.backend_vector_client]

  family                   = "${local.name_prefix}-app"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = var.backend_execution_role_arn
  task_role_arn            = data.aws_iam_role.lab.arn

  lifecycle {
    precondition {
      condition     = var.legal_resolution_enabled && var.chroma_collection == local.corpus_release.collection
      error_message = "El servicio requiere la procedencia habilitada y la colección declarada en el paquete Gold."
    }

    precondition {
      condition     = var.backend_image_digest != null
      error_message = "La tarea de backend requiere backend_image_digest."
    }

    precondition {
      condition = (
        can(regex("^arn:aws:iam::[0-9]{12}:role/[A-Za-z0-9/+=,.@_-]+$", var.backend_execution_role_arn)) &&
        try(split(":", var.backend_execution_role_arn)[4] == data.aws_caller_identity.current.account_id, false) &&
        (
          var.academy_lab_account_id == null
          ? (
            try(!endswith(var.backend_execution_role_arn, "/LabRole"), false) &&
            var.backend_execution_role_arn != data.aws_iam_role.lab.arn
          )
          : (
            var.backend_execution_role_arn == "arn:aws:iam::${var.academy_lab_account_id}:role/LabRole" &&
            var.backend_execution_role_arn == data.aws_iam_role.lab.arn
          )
        )
      )
      error_message = "El backend requiere un rol de ejecución dedicado de la cuenta activa, o el LabRole exacto de la cuenta Academy declarada."
    }

    precondition {
      condition = (
        var.postgres_secret_arn != null && var.jwt_secret_arn != null &&
        can(regex("^[A-Za-z0-9-]{32,64}$", var.postgres_secret_version_id)) &&
        length(local.llm_secret_refs) > 0 &&
        length(distinct(local.task_secret_arns)) == length(local.task_secret_arns) &&
        alltrue([
          for arn in local.task_secret_arns :
          can(regex("^arn:aws:secretsmanager:${var.aws_region}:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{6}$", arn)) &&
          try(split(":", arn)[4] == split(":", var.backend_execution_role_arn)[4], false)
        ])
      )
      error_message = "Se requieren las referencias de PostgreSQL (con versión fija), JWT y al menos un proveedor LLM en la cuenta y región del rol de ejecución."
    }
  }

  volume {
    name = "postgres-data"
    efs_volume_configuration {
      file_system_id     = aws_efs_file_system.postgres.id
      transit_encryption = "ENABLED"
      authorization_config {
        access_point_id = aws_efs_access_point.postgres.id
        iam             = "ENABLED"
      }
    }
  }

  container_definitions = jsonencode([
    # ── Postgres ──────────────────────────────────────────────────────────────
    {
      name  = "postgres"
      image = var.postgres_image_digest == null ? "postgres:16-alpine" : "postgres@${var.postgres_image_digest}"
      # EFS no permite chown desde root; correr como postgres (uid 999) evita el intento
      user    = "999:999"
      command = ["sh", "-c", "rm -f /var/lib/postgresql/data/postmaster.pid && docker-entrypoint.sh postgres"]

      portMappings = [{
        containerPort = 5432
        protocol      = "tcp"
      }]

      healthCheck = {
        command     = ["CMD-SHELL", "pg_isready -U atlas -d atlas"]
        interval    = 10
        timeout     = 5
        retries     = 5
        startPeriod = 60
      }

      environment = [
        { name = "POSTGRES_DB", value = "atlas" },
        { name = "POSTGRES_USER", value = "atlas" }
      ]

      secrets = [
        for name, reference in local.postgres_secret_fields :
        { name = name, valueFrom = reference } if name == "POSTGRES_PASSWORD"
      ]

      mountPoints = [{
        sourceVolume  = "postgres-data"
        containerPath = "/var/lib/postgresql/data"
        readOnly      = false
      }]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "postgres"
        }
      }

      essential = true
    },
    # ── Backend ───────────────────────────────────────────────────────────────
    {
      name  = "backend"
      image = var.backend_image_digest == null ? "${aws_ecr_repository.backend.repository_url}:${var.backend_image_tag}" : "${aws_ecr_repository.backend.repository_url}@${var.backend_image_digest}"

      portMappings = [{
        containerPort = 8080
        protocol      = "tcp"
      }]

      environment = concat(local.llm_model_overrides, [
        { name = "JWT_ALGORITHM", value = var.jwt_algorithm },
        { name = "JWT_EXPIRE_MINUTES", value = tostring(var.jwt_expire_minutes) },
        { name = "CHROMA_HOST", value = var.chroma_host },
        { name = "CHROMA_PORT", value = tostring(var.chroma_port) },
        { name = "CHROMA_COLLECTION", value = var.chroma_collection },
        { name = "RAG_VIGENCIA_FECHA_CORTE", value = local.corpus_release.vigencia_fecha_corte },
        { name = "OLLAMA_BASE_URL", value = var.ollama_base_url },
        { name = "OLLAMA_EMBEDDING_MODEL", value = var.ollama_embedding_model },
        { name = "QUERY_ENRICHMENT_ENABLED", value = tostring(var.query_enrichment_enabled) },
        { name = "S3_BUCKET_NAME", value = var.s3_bucket_name },
        { name = "REGISTER_ENABLED", value = tostring(var.register_enabled) },
        { name = "ALB_TRUSTED_PROXY_CIDRS", value = join(",", sort([for subnet in data.aws_subnet.alb : subnet.cidr_block])) },
        { name = "AUTH_RATE_LIMIT_MODE", value = "enforce" },
        { name = "RAG_RATE_LIMIT_MODE", value = "enforce" },
        { name = "TITLE_RATE_LIMIT_MODE", value = "enforce" }
      ], local.legal_resolution_environment)

      secrets = [
        for name, reference in local.backend_secret_refs : { name = name, valueFrom = reference }
      ]

      dependsOn = [{
        containerName = "postgres"
        condition     = "HEALTHY"
      }]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "backend"
        }
      }

      essential = true
    }
  ])
}

# ── Task Definition: Frontend ─────────────────────────────────────────────────

resource "aws_ecs_task_definition" "frontend" {
  family                   = "${local.name_prefix}-frontend"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = data.aws_iam_role.lab.arn
  task_role_arn            = data.aws_iam_role.lab.arn

  lifecycle {
    precondition {
      condition     = var.frontend_image_digest != null
      error_message = "La tarea de frontend requiere frontend_image_digest."
    }
  }

  container_definitions = jsonencode([{
    name  = "frontend"
    image = var.frontend_image_digest == null ? "${aws_ecr_repository.frontend.repository_url}:${var.frontend_image_tag}" : "${aws_ecr_repository.frontend.repository_url}@${var.frontend_image_digest}"

    portMappings = [{
      containerPort = 3000
      protocol      = "tcp"
    }]

    environment = [
      { name = "NODE_ENV", value = "production" },
      { name = "PORT", value = "3000" }
    ]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.frontend.name
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "frontend"
      }
    }

    essential = true
  }])
}

# ── ECS Service: App ──────────────────────────────────────────────────────────

resource "aws_ecs_service" "app" {
  name                               = "${local.name_prefix}-app"
  cluster                            = aws_ecs_cluster.main.id
  task_definition                    = aws_ecs_task_definition.app.arn
  desired_count                      = 1
  launch_type                        = "FARGATE"
  enable_execute_command             = true
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  network_configuration {
    subnets          = data.aws_subnets.default.ids
    security_groups  = [aws_security_group.app.id, data.aws_security_group.backend_vector_client.id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.backend.arn
    container_name   = "backend"
    container_port   = 8080
  }

  depends_on = [
    aws_lb_listener.http,
    aws_efs_mount_target.postgres
  ]
}

# ── ECS Service: Frontend ─────────────────────────────────────────────────────

resource "aws_ecs_service" "frontend" {
  name            = "${local.name_prefix}-frontend"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.frontend.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = data.aws_subnets.default.ids
    security_groups  = [aws_security_group.frontend.id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.frontend.arn
    container_name   = "frontend"
    container_port   = 3000
  }

  depends_on = [aws_lb_listener.http]
}
