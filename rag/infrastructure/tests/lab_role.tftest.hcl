mock_provider "aws" {}

override_data {
  target = data.aws_vpc.default
  values = { id = "vpc-00000000000000000" }
}

override_data {
  target = data.aws_subnets.default
  values = { ids = ["subnet-00000000000000000"] }
}

override_data {
  target = data.aws_subnet.alb
  values = { cidr_block = "10.0.10.0/24" }
}

override_data {
  target = data.aws_caller_identity.current
  values = { account_id = "111111111111" }
}

override_data {
  target = data.aws_iam_role.lab
  values = { arn = "arn:aws:iam::111111111111:role/Labrole" }
}

override_data {
  target = data.aws_security_group.backend_vector_client
  values = { vpc_id = "vpc-00000000000000000", name = "rag-playas-vector-client" }
}

override_data {
  target = data.aws_vpc_security_group_rules.backend_vector_client
  values = { ids = [] }
}

variables {
  academy_lab_account_id      = null
  backend_vector_client_sg_id = "sg-00000000000000000"
  chroma_host                 = "172.31.20.10"
  ollama_base_url             = "http://172.31.20.11:11434"
  backend_execution_role_arn  = "arn:aws:iam::111111111111:role/AtlasExecution"
  backend_image_digest        = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  postgres_secret_arn         = "arn:aws:secretsmanager:us-east-1:111111111111:secret:pg-ABC123"
  postgres_secret_version_id  = "11111111111111111111111111111111"
  jwt_secret_arn              = "arn:aws:secretsmanager:us-east-1:111111111111:secret:jwt-ABC123"
  openai_api_key_secret_arn   = "arn:aws:secretsmanager:us-east-1:111111111111:secret:openai-ABC123"
}

run "default_keeps_the_dedicated_role" {
  command = apply
  plan_options {
    target = [aws_ecs_task_definition.app]
  }

  assert {
    condition = (
      aws_ecs_task_definition.app.execution_role_arn == "arn:aws:iam::111111111111:role/AtlasExecution" &&
      aws_ecs_task_definition.app.task_role_arn == data.aws_iam_role.lab.arn
    )
    error_message = "Se esperaba un rol de ejecución dedicado y el rol de tarea de IAM."
  }

  assert {
    condition = alltrue([
      for entry in [
        { name = "ALB_TRUSTED_PROXY_CIDRS", value = "10.0.10.0/24" },
        { name = "AUTH_RATE_LIMIT_MODE", value = "enforce" },
        { name = "RAG_RATE_LIMIT_MODE", value = "enforce" },
        { name = "TITLE_RATE_LIMIT_MODE", value = "enforce" }
        ] : anytrue([
          for configured in jsondecode(aws_ecs_task_definition.app.container_definitions)[1].environment :
          configured.name == entry.name && configured.value == entry.value
      ])
    ])
    error_message = "Se esperaba la red del ALB y los tres límites activos en ECS."
  }
}

run "default_rejects_the_iam_role_with_different_case" {
  command = plan
  plan_options {
    target = [aws_ecs_task_definition.app]
  }

  variables {
    backend_execution_role_arn = "arn:aws:iam::111111111111:role/Labrole"
  }

  expect_failures = [aws_ecs_task_definition.app]
}

run "vector_identity_group_must_have_no_rules" {
  command = plan
  plan_options {
    target = [data.aws_vpc_security_group_rules.backend_vector_client]
  }

  override_data {
    target = data.aws_vpc_security_group_rules.backend_vector_client
    values = { ids = ["sgr-00000000000000000"] }
  }

  expect_failures = [data.aws_vpc_security_group_rules.backend_vector_client]
}

run "vector_identity_group_accepts_null_for_empty_result" {
  command = plan
  plan_options {
    target = [data.aws_vpc_security_group_rules.backend_vector_client]
  }

  override_data {
    target = data.aws_vpc_security_group_rules.backend_vector_client
    values = { ids = null }
  }
}
