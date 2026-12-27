data "aws_region" "current" {}

data "aws_ec2_managed_prefix_list" "instance_connect" {
  name = "com.amazonaws.${data.aws_region.current.name}.ec2-instance-connect"
}

# This group identifies the backend before the ECS stack exists. It opens no
# ports itself; ECS keeps its application group for ALB ingress and egress.
data "aws_vpc" "default" {
  default = true
}

data "aws_security_group" "bastion" {
  id = var.bastion_security_group_id

  lifecycle {
    postcondition {
      condition     = self.vpc_id == data.aws_vpc.default.id
      error_message = "El grupo del bastion debe pertenecer a la VPC por defecto del despliegue."
    }
  }
}

resource "aws_security_group" "backend_vector_client" {
  name        = "${var.project}-vector-client"
  description = "Identidad del backend para consultar Ollama y Chroma por red privada"
  vpc_id      = data.aws_vpc.default.id
  ingress     = []
  egress      = []

  tags = {
    Name = "${var.project}-vector-client"
  }
}
