# ------------------------------------------------------------------------------
# AMI: Ubuntu Server 24.04 LTS (última versión disponible)
# ------------------------------------------------------------------------------
data "aws_ami" "ubuntu_24" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

# ------------------------------------------------------------------------------
# ChromaDB — Security Group
# ------------------------------------------------------------------------------
resource "aws_security_group" "chromadb" {
  name        = "${var.project}-chromadb"
  description = "Permite SSH y trafico ChromaDB (puerto 8000)"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "SSH"
    from_port       = 22
    to_port         = 22
    protocol        = "tcp"
    security_groups = [data.aws_security_group.bastion.id]
    prefix_list_ids = [data.aws_ec2_managed_prefix_list.instance_connect.id]
  }

  ingress {
    description     = "ChromaDB API"
    from_port       = 8000
    to_port         = 8000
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
    Name = "${var.project}-chromadb-sg"
  }
}

# ------------------------------------------------------------------------------
# ChromaDB — EC2 Instance
# ------------------------------------------------------------------------------
resource "aws_instance" "chromadb" {
  ami                    = var.chromadb_ami_id == null ? data.aws_ami.ubuntu_24.id : var.chromadb_ami_id
  instance_type          = "t3.large"
  key_name               = var.key_pair_name
  vpc_security_group_ids = [aws_security_group.chromadb.id]

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
  }

  user_data = file("${path.module}/scripts/ec2_chroma_db.sh")

  tags = {
    Name = "${var.project}-chromadb"
  }
}

# ------------------------------------------------------------------------------
# ChromaDB — Elastic IP
# ------------------------------------------------------------------------------
resource "aws_eip" "chromadb" {
  domain = "vpc"

  tags = {
    Name = "${var.project}-chromadb-eip"
  }
}

resource "aws_eip_association" "chromadb" {
  instance_id   = aws_instance.chromadb.id
  allocation_id = aws_eip.chromadb.id
}
