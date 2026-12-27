# ------------------------------------------------------------------------------
# Ollama Embeddings — Security Group
# ------------------------------------------------------------------------------
resource "aws_security_group" "ollama" {
  name        = "${var.project}-ollama"
  description = "Permite SSH y trafico Ollama (puerto 11434)"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "SSH"
    from_port       = 22
    to_port         = 22
    protocol        = "tcp"
    security_groups = [data.aws_security_group.bastion.id]
  }

  # Preserve the existing Instance Connect rule without replacing it to add a description.
  ingress {
    from_port       = 22
    to_port         = 22
    protocol        = "tcp"
    prefix_list_ids = [data.aws_ec2_managed_prefix_list.instance_connect.id]
  }

  ingress {
    description     = "Ollama API"
    from_port       = 11434
    to_port         = 11434
    protocol        = "tcp"
    security_groups = [data.aws_security_group.bastion.id, aws_security_group.backend_vector_client.id]
  }

  egress {
    description = "Salida sin restricciones"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project}-ollama-sg"
  }
}

# ------------------------------------------------------------------------------
# Ollama Embeddings — EC2 Instance
# ------------------------------------------------------------------------------
resource "aws_instance" "ollama" {
  ami                    = var.ollama_ami_id == null ? data.aws_ami.ubuntu_24.id : var.ollama_ami_id
  instance_type          = "t3.large"
  key_name               = var.key_pair_name
  vpc_security_group_ids = [aws_security_group.ollama.id]

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
  }

  user_data = file("${path.module}/scripts/ec2_ollama_embeddings.sh")

  tags = {
    Name = "${var.project}-ollama"
  }
}

# ------------------------------------------------------------------------------
# Ollama Embeddings — Elastic IP
# ------------------------------------------------------------------------------
resource "aws_eip" "ollama" {
  domain = "vpc"

  tags = {
    Name = "${var.project}-ollama-eip"
  }
}

resource "aws_eip_association" "ollama" {
  instance_id   = aws_instance.ollama.id
  allocation_id = aws_eip.ollama.id
}
