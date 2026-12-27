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
| `scripts/` | Herramientas que coordinan varios componentes | [Despliegue desde bastion](rag/infrastructure/README.md#desplegar-desde-un-bastion) |

`rag/` e `ingesta/` son proyectos Python independientes, con sus propios
entornos y locks. El frontend utiliza Bun dentro del workspace de `rag/`.
No se necesita mover carpetas ni compartir un entorno para trabajar en ellos.
Para desarrollo local, empezar por el README del componente. Ver
[CONTRIBUTING.md](CONTRIBUTING.md) para ramas, alcance y controles de cambios.

## Operación en AWS

Para desplegar la versión estable en AWS Academy, usa una copia de `main`
publicada y su [guía de despliegue por Session Manager](https://github.com/jpospinalo/playas/blob/main/rag/infrastructure/README.md#desplegar-desde-un-bastion).
El lanzador usa la `vockey` del lab, sin pedir una IP administrativa fija.
Cada rama tiene su propia configuración. Consulta la guía de [Infraestructura
RAG](rag/infrastructure/README.md) de tu copia para el despliegue de desarrollo,
el encendido, el apagado y el respaldo de PostgreSQL.
La [recuperación de Gold A](data/chroma-releases/README.md) describe el
paquete, el perfil de embeddings y la verificación de la colección.

## Evaluación de calidad

La evaluación está en [`rag/evaluation/`](rag/evaluation/README.md): qué aporta la rama `julian-rincon/evaluacion-ragas-linea-base` sobre `corpus`, cómo correr cada herramienta y qué cifras hay.

- **Cambio en el RAG** respecto a `corpus` (`4f63c15`; la rama se basa en ese commit y `origin/corpus` avanzó después, hoy en `96e6281`, sin fusionar aquí): con corte de vigencia activo, la instrucción temporal llega al generador aunque no se recupere ningún fragmento controlado, y pide tratar el pasado sin fecha. Es el único cambio de comportamiento del backend; su efecto en las respuestas no se ha medido con un LLM.
- **Herramientas:** métricas fijas sin LLM con línea base, comparador offline de paquetes Gold, línea base RAGAS por fases y registro de corridas.
- **Gold vigente frente a r5:** no comparable, porque el comparador no supera su control de paridad ([JSON](rag/evaluation/resultados/2026-12-27/paridad.json), [detalle](rag/evaluation/resultados/README.md)).
- **Última línea base con juez** (2026-11-01, corpus de 5.862 fragmentos, no es el Gold vigente): 52 de 65 respuestas correctas, faithfulness 0,88, context recall 0,85, Factual F1 0,66 y Answer Accuracy 0,73 ([CSV](rag/evaluation/registro/evaluaciones.csv)). **Sin JSON versionado; no reproducibles hoy:** solo constan en ese CSV.

`scripts/integrar_corpus.sh` fusiona `origin/corpus` en la rama actual, corre las verificaciones y compara las métricas sin LLM antes y después; no hace push.
