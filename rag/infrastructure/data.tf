data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

data "aws_subnet" "alb" {
  for_each = toset(data.aws_subnets.default.ids)
  id       = each.value
}

data "aws_caller_identity" "current" {}

data "aws_region" "current" {}

data "aws_security_group" "backend_vector_client" {
  id = var.backend_vector_client_sg_id

  lifecycle {
    postcondition {
      condition     = self.vpc_id == data.aws_vpc.default.id
      error_message = "El grupo de acceso vectorial debe pertenecer a la misma VPC que ECS."
    }

    postcondition {
      condition     = self.name == "${var.project}-vector-client"
      error_message = "El grupo indicado debe ser el grupo cliente del estado vectorial."
    }
  }
}

# Este grupo solo identifica al cliente vectorial. Una regla añadida aquí
# podría admitir tráfico a la tarea que no llega desde el SG del ALB.
data "aws_vpc_security_group_rules" "backend_vector_client" {
  filter {
    name   = "group-id"
    values = [data.aws_security_group.backend_vector_client.id]
  }

  lifecycle {
    postcondition {
      condition     = self.ids == null ? true : length(self.ids) == 0
      error_message = "El grupo cliente vectorial debe estar libre de reglas propias."
    }
  }
}
