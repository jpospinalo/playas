output "chromadb_public_ip" {
  description = "IP publica estatica de la instancia ChromaDB"
  value       = aws_eip.chromadb.public_ip
}

output "chromadb_public_dns" {
  description = "DNS publico de la instancia ChromaDB"
  value       = aws_eip.chromadb.public_dns
}

output "chromadb_instance_id" {
  description = "ID de la instancia EC2 ChromaDB"
  value       = aws_instance.chromadb.id
}

output "ollama_public_ip" {
  description = "IP publica estatica de la instancia Ollama"
  value       = aws_eip.ollama.public_ip
}

output "ollama_public_dns" {
  description = "DNS publico de la instancia Ollama"
  value       = aws_eip.ollama.public_dns
}

output "ollama_instance_id" {
  description = "ID de la instancia EC2 Ollama"
  value       = aws_instance.ollama.id
}

output "chromadb_private_ip" {
  description = "Destino privado de la API ChromaDB desde backend y bastion"
  value       = aws_instance.chromadb.private_ip
}

output "ollama_private_ip" {
  description = "Destino privado de la API Ollama desde backend y bastion"
  value       = aws_instance.ollama.private_ip
}

output "backend_vector_client_sg_id" {
  description = "Grupo de acceso que debe añadirse únicamente a la tarea backend de ECS"
  value       = aws_security_group.backend_vector_client.id
}

output "vpc_id" {
  description = "VPC común acreditada para bastion, servidores vectoriales y ECS"
  value       = data.aws_vpc.default.id
}
