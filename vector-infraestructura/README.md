# vector-infraestructura

Infraestructura Terraform para las instancias EC2 que soportan el sistema RAG:

- **Ollama** — servidor de embeddings (`embeddinggemma:latest`) en el puerto 11434
- **ChromaDB** — base de datos vectorial (`chromadb/chroma:1.3.5`) en el puerto 8000

Cada instancia recibe una **Elastic IP estática** que no cambia entre reinicios.
Las APIs usan sus **IP privadas**: 8000 y 11434 admiten únicamente el grupo
del bastion y el grupo de acceso añadido a la tarea backend de ECS.

- **Bastion:** en Academy, usa **Session Manager** con el perfil existente de
  `LabRole` cuando la instancia figure como administrada.
- **Ollama y Chroma:** en la consola EC2, usa **EC2 Instance Connect** con el
  usuario `ubuntu`. Las AMI personalizadas deben incluir EC2 Instance Connect.
  Ambos grupos admiten TCP 22 desde la lista regional administrada por AWS y
  conservan el acceso SSH desde el bastion.

---

## Requisitos previos

| Herramienta | Versión mínima | Verificar |
|---|---|---|
| Terraform | 1.7 | `terraform version` |
| AWS CLI | 2.x | `aws --version` |
| Python | 3.11 | `python3 --version` |
| curl | cualquiera | `curl --version` |

**Credenciales AWS** configuradas con permisos para crear EC2, Elastic IP y Security Groups:

```bash
# Opción A — variables de entorno (AWS Academy / voclabs)
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...
export AWS_SESSION_TOKEN=...

# Opción B — perfil en ~/.aws/credentials
aws configure --profile rag-playas
export AWS_PROFILE=rag-playas
```

**Key pair de EC2** existente en la región `us-east-1`. El nombre por defecto es `vockey`; se puede cambiar en `variables.tf` o pasando `-var key_pair_name=<nombre>`.

Ejecutar desde el bastion acreditado de la misma VPC. El script comprueba su
identidad, región, grupos asociados y destinos; no admite ejecutar desde el
Mac y sustituir un destino privado por la IP pública. El lanzador transmite
el grupo real del bastion como `bastion_security_group_id` a Terraform.
El perfil AWS actual admite `project = "rag-playas"`,
`environment = "prod"` y región `us-east-1`. Otra combinación requiere
preparar y verificar sus identidades y contratos; no se admite cambiar solo
una etiqueta y reutilizar los permisos del perfil anterior.
Los lanzadores administrados leen un único `terraform.tfvars` concreto;
rechazan archivos automáticos, `terraform.tfvars.json`, argumentos
`TF_CLI_ARGS` implícitos y variables de perfil contradictorias. Una operación
que necesite otra composición de variables requiere preparación separada.

---

## Despliegue con el script

El script `scripts/deploy.sh` automatiza todo el proceso en un solo comando.

En una instancia nueva, el arranque usa la imagen de Ollama `0.40.13`
fijada por digest y un disco raíz de 30 GiB para alojar la imagen y el
modelo. Antes de restaurar Gold A, el restaurador comprueba la versión,
el digest de `embeddinggemma:latest` y su perfil. Si el alias del modelo
cambia en el registro, la restauración se detiene antes de escribir en
Chroma.

### Ejecución

Ejecuta el script desde la raíz del repositorio (`playas/`) en el bastion
Ubuntu.

```bash
./vector-infraestructura/scripts/deploy.sh
```

Con aprobación automática (sin confirmación interactiva de Terraform):

```bash
./vector-infraestructura/scripts/deploy.sh --auto-approve
```

Usa `--reuse-existing` para retomar el despliegue vectorial desde el mismo
checkout del bastion, con Terraform ya inicializado y el estado del despliegue
previo disponible.

```bash
./vector-infraestructura/scripts/deploy.sh --reuse-existing
```

Este modo omite `terraform init` y `terraform apply`. Exige los outputs privados
y el grupo de acceso del estado existente, y comprueba que las reglas ya estén
restringidas. No convierte un despliegue antiguo en privado ni recurre a una
dirección pública si falta un output. Después espera a que ambos servicios estén
disponibles. Si la colección fijada de Gold A ya existe, comprueba que coincida.
Si falta, crea la colección y carga los vectores del paquete verificado.

El script guarda un recibo de la operación. Si la verificación termina bien,
actualiza `rag/.env` cuando existe y prepara
`rag/infrastructure/terraform.tfvars`. El despliegue de ECS se ejecuta después.

### Qué hace el script

1. Comprueba localmente la entrega Gold A fijada, antes de Terraform.
2. En el modo normal, crea o actualiza las EC2 y un grupo de acceso sin
   entrada propia para la tarea backend. En ambos modos, obtiene las IP
   privadas y valida sus asociaciones y reglas antes de consultar las APIs.
3. Espera a ChromaDB y al modelo de embeddings, sin generarlos desde el restaurador.
4. Verifica el perfil de consulta y restaura `gold-a-cc7bf44b54a9` en
   `rag_playas_gold_a_cc7bf44b54a9`, con los vectores existentes.
5. Contrasta IDs, textos, metadata y vectores. Si la colección ya existe,
   solo comprueba que coincida completamente; no la sobrescribe ni completa.
6. Solo después actualiza `rag/.env` y `rag/infrastructure/terraform.tfvars`
   con el destino, colección y modelo comprobados. Conserva las referencias
   ECS suministradas en ese archivo. El equipo de infraestructura prepara
   esas referencias en [el paso de ECS](../rag/infrastructure/README.md#referencias-de-secretos-de-ecs).

Un fallo detiene el proceso. No se seleccionan exports por fecha ni se utiliza
el respaldo de julio como alternativa. `rag_playas` y las entregas anteriores
se conservan como históricos. Un recibo de carga incompleta se conserva para
conciliar por lectura antes de decidir una reparación.

### Después del script

Continuar en el
[despliegue de la aplicación en ECS](../rag/infrastructure/README.md#desplegar-desde-un-equipo-preparado).

## Preparación manual

Terraform aprovisiona recursos; no equivale a restaurar y validar el corpus.
Si se usa `terraform apply` directamente, completar después las comprobaciones
y la configuración descritas en la
[guía de recuperación de Gold A](../data/chroma-releases/README.md).
Proporcionar el `bastion_security_group_id` acreditado en la misma VPC. Los
outputs `chromadb_private_ip`, `ollama_private_ip` y
`backend_vector_client_sg_id` se generan al aplicar; no sustituirlos por EIP.
El último se pasa a ECS y se añade solo a la tarea `app`, sin reemplazar su
grupo de aplicación. El primer despliegue puede tener ese grupo vacío hasta
que se cree ECS.

Para desarrollo, `localhost` continúa siendo válido con servicios locales o
un túnel autorizado. Las guardas de este despliegue AWS no modifican la
configuración de la aplicación ni el `.env` del equipo del desarrollador.

### Cambiar solo la red de un laboratorio existente

No ejecutar este restaurador ni el lanzador completo para migrar únicamente
reglas y endpoints. Revisar planes específicos sobre los estados existentes,
sin reemplazar EC2, discos o imágenes, y conservar colección y modelo. El
cambio de red y la actualización de ECS no son atómicos: acordar una ventana
de mantenimiento. No reabrir las APIs como recuperación de un fallo. Ver la
[operación de ECS](../rag/infrastructure/README.md#red-privada-y-migraciones).

Antes del plan, registrar la AMI real de cada instancia existente y fijarla
en `chromadb_ami_id` y `ollama_ami_id`. Así una nueva AMI publicada no convierte
el ajuste de red en un reemplazo de servidores. Ambos valores son opcionales:
`null` conserva la selección de la AMI más reciente para un despliegue nuevo.
Un pin debe corresponder a la instancia acreditada, sin copiar IDs de otro
laboratorio. Si el plan todavía propone un reemplazo, detener y diagnosticar;
no ocultarlo con `ignore_changes` ni editar el estado para aparentar igualdad.

El [restaurador dedicado](../data/restore_gold_release.py) admite `--check`
para verificación estrictamente local. La operación con `--execute` requiere
confirmar el servidor, conservar un recibo nuevo y evitar otras escrituras.
No genera embeddings ni borra colecciones. El importador genérico queda para
recuperaciones históricas expresamente seleccionadas.

## Persistencia

En Academy, se aplica la misma
[política de estado local y desechable](../rag/infrastructure/README.md#estado-de-terraform-en-academy)
a la infraestructura vectorial y a ECS.

El contenedor nuevo monta `/opt/chroma-data` en `/data`, la ruta utilizada por
la imagen acreditada. Esto no migra contenedores existentes, ni conserva los
datos cuando se destruye la EC2 o termina el laboratorio. No reprovisionar una
instancia con datos sin resguardar. El paquete Gold versionado permite recuperar
la entrega en otro destino compatible.

---

## Destruir la infraestructura

```bash
cd vector-infraestructura
terraform destroy
```

> Las Elastic IPs se liberan automáticamente. Los datos en las EC2 **no persisten** — si necesitas conservar el índice ChromaDB, exporta la colección antes de destruir.
> Antes de retirar el grupo de acceso vectorial, ECS debe haber liberado su
> asociación. Destruir primero el estado vectorial puede fallar por esa
> dependencia entre estados.

---

## Variables

| Variable | Por defecto | Descripción |
|---|---|---|
| `project` | `rag-playas` | Proyecto del perfil privado acreditado |
| `environment` | `prod` | Entorno admitido por este perfil |
| `key_pair_name` | `vockey` | Key pair EC2 para acceso SSH |
| `bastion_security_group_id` | Obligatorio | Grupo realmente asociado al bastion, en la VPC acreditada |
| `chromadb_ami_id` | `null` | AMI acreditada de Chroma existente; `null` selecciona la más reciente en un despliegue nuevo |
| `ollama_ami_id` | `null` | AMI acreditada de Ollama existente; `null` selecciona la más reciente en un despliegue nuevo |

Para sobreescribir alguna variable crea un archivo `terraform.tfvars` en este directorio:

```hcl
key_pair_name = "mi-key-pair"
```
