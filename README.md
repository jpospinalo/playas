# ATLAS — Orientación normativa y jurisprudencial sobre playas

Sistema agéntico de orientación normativa y jurisprudencial sobre playas en Colombia.

Para consultar o evaluar la colección Gold A, empezar por
[Usar Gold A en ATLAS](rag/docs/DESPLIEGUE.md#usar-gold-a-en-atlas).

## Organización y documentación

| Directorio | Responsabilidad | Documentación |
|---|---|---|
| `rag/` | API, agente, frontend y evaluación | [RAG](rag/README.md) |
| `ingesta/` | Conversión, seccionado y enriquecimiento de documentos | [Ingesta](ingesta/README.md) |
| `vector-infraestructura/` | EC2 de ChromaDB y Ollama | [Infraestructura vectorial](vector-infraestructura/README.md) |
| `rag/infrastructure/` | ECS, ALB, ECR y EFS de la aplicación | [Infraestructura RAG](rag/infrastructure/README.md) |
| `ingesta/infrastructure/` | Bucket S3 de las capas del pipeline | [Scripts de ingesta](ingesta/docs/SCRIPTS.md#infraestructura-responsabilidades) |
| `data/` | Corpus versionado, inventario, campos de Gold y respaldos de ChromaDB | [Corpus y datos](data/README.md) |
| `scripts/` | Herramientas que coordinan varios componentes | [Instalar o actualizar AWS con un comando](rag/infrastructure/README.md#desplegar-desde-un-bastion) |

`rag/` e `ingesta/` son proyectos Python independientes, con sus propios
entornos y locks. El frontend utiliza Bun dentro del workspace de `rag/`.
No se necesita mover carpetas ni compartir un entorno para trabajar en ellos.
Para desarrollo local, empezar por el README del componente. Ver
[CONTRIBUTING.md](CONTRIBUTING.md) para ramas, alcance y controles de cambios.

## Operación en AWS

Para desplegar la versión estable en AWS Academy, usa una copia de `main`
publicada y su [guía de despliegue por Session Manager](https://github.com/jpospinalo/playas/blob/main/rag/infrastructure/README.md#desplegar-desde-un-bastion).
El lanzador usa la `vockey` del lab, sin pedir una IP administrativa fija.
Para instalar o actualizar el lab con una versión publicada de `corpus`,
ejecuta `./scripts/deploy_bastion_ec2.sh` desde una copia limpia de esa rama.
Consulta la [guía de actualización](rag/infrastructure/README.md#actualizar-un-lab-existente).
Cada rama tiene su propia configuración. Consulta la guía de [Infraestructura
RAG](rag/infrastructure/README.md) de tu copia para el despliegue de desarrollo,
el encendido, el apagado y el respaldo de PostgreSQL.
La [recuperación de Gold A](data/chroma-releases/README.md) describe el
paquete, el perfil de embeddings y la verificación de la colección.
