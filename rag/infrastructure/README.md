# Infraestructura RAG — ECS Fargate

Terraform que provisiona el despliegue en AWS del backend + frontend del
subsistema RAG: ALB, ECS Fargate, ECR, EFS (volumen de Postgres). Esta es
la alternativa a un despliegue de un solo host con Docker Compose — ver
[`../docs/DESPLIEGUE.md`](../docs/DESPLIEGUE.md) para esa otra vía.

No incluye ChromaDB ni Ollama: esos servicios se provisionan por separado
en `../../vector-infraestructura/` (EC2). Tampoco incluye el bucket S3 del
pipeline de datos, provisionado en `../../ingesta/infrastructure/`.

---

## Requisitos previos

- Terraform ≥ 1.7, AWS CLI 2.x, Docker, Python ≥ 3.11 y credenciales AWS
  con permisos para ECS, ECR, ALB, EFS, IAM y EC2.
- ChromaDB y Ollama disponibles para el despliegue directo de ECS. Ver
  [infraestructura vectorial](../../vector-infraestructura/README.md).
- Ejecutar despliegue y encendido desde el bastion acreditado, ya encendido,
  en la misma VPC. Sus APIs usan IP privadas y no son accesibles directamente
  desde el portátil. Desde el Mac se accede a esa sesión; no se reabren puertos.
- `terraform.tfvars` (copiar de `terraform.tfvars.example`) con los endpoints
  vectoriales, `backend_vector_client_sg_id` y las
  [referencias de secretos de ECS](#referencias-de-secretos-de-ecs).
- Session Manager Plugin para cargar usuarios semilla o exportar PostgreSQL
  mediante ECS Exec. La exportación usa también `uv` y el entorno de `rag/`.

ECS pasa `openai_model`, `openrouter_model` y `gemini_model` al backend
solo cuando se fijan en Terraform. Al omitirlos, se aplican los valores de
[`backend/rag/config.py`](../backend/rag/config.py). Antes de actualizar un
entorno que dependía de los antiguos valores de Terraform, fija su modelo
actual en `terraform.tfvars` si necesitas conservarlo. La selección de
proveedor sigue el orden OpenAI, OpenRouter y Gemini según las claves presentes.

En AWS Academy, configurar las credenciales de la sesión de laboratorio y
usar el rol `LabRole` para los flujos que lo requieran. La ejecución de la
tarea backend usa el rol dedicado configurado en `backend_execution_role_arn`
salvo la opción explícita para la [cuenta Academy](#referencias-de-secretos-de-ecs).
El [README de infraestructura vectorial](../../vector-infraestructura/README.md#requisitos-previos)
describe cómo cargar las credenciales y preparar el par de claves.

`scripts/deploy.sh` verifica Gold A y el modelo antes de aplicar
Terraform y selecciona `rag_playas_gold_a_f1f52a8d992d`, incluso si el archivo
de variables conserva otro nombre. Debe haberse completado el paso vectorial;
ECS solo verifica y no restaura datos. Antes de contactar esos endpoints,
valida contexto, región, VPC, grupo de acceso y coincidencia con las IP
privadas acreditadas; rechaza variables públicas u obsoletas. La colección anterior permanece intacta.
El perfil AWS de este recorrido es `project = "rag-playas"`,
`environment = "prod"`, región `us-east-1` y clúster `rag-playas-prod`.
Terraform y las guardas rechazan otros perfiles; preparar su soporte por
separado evita acreditar un entorno y modificar otro. El desarrollo local
no queda sujeto a esa restricción.
Los lanzadores administrados usan un único archivo `terraform.tfvars`
concreto. No combinan archivos automáticos ni `terraform.tfvars.json`, y
rechazan argumentos Terraform implícitos o variables de perfil
contradictorias antes de contactar servicios o reconciliar estados.
Ver [entrega y recuperación](../../data/chroma-releases/README.md).

Terraform solo es necesario para **provisionar/desplegar** (`deploy.sh`,
`push_images.sh`, `terraform plan/apply/destroy`). Las operaciones diarias
de encendido/apagado (`start.sh`/`stop.sh`) **no usan Terraform en absoluto**:
descubren los recursos directamente contra la API de AWS por tag/nombre
(EC2 por `tag:Name`, ECS por nombre de clúster/servicio, el ALB por su
nombre), así que funcionan aunque no tengas el state de Terraform
inicializado localmente. `start.sh` requiere además Python y `curl`, y debe
ejecutarse desde el bastion por sus comprobaciones privadas. `stop.sh` conserva
su funcionamiento mediante AWS CLI, sin acceso a las APIs vectoriales.

## Recursos que provisiona

| Archivo | Recursos |
|---|---|
| `ecs.tf` | Clúster ECS, definición de tarea (backend + sidecar Postgres en la misma tarea), servicios `app` y `frontend` |
| `alb.tf` | Application Load Balancer, listeners, target groups |
| `ecr.tf` | Repositorios ECR para las imágenes de backend y frontend |
| `efs.tf` | Volumen EFS para los datos de Postgres (persisten entre despliegues) |
| `security_groups.tf` | Grupos de seguridad de ALB/ECS/EFS |
| `iam.tf` | Roles y políticas de ejecución/tarea de ECS |
| `variables.tf` | Todas las variables de entrada (ver `terraform.tfvars.example`) |
| `outputs.tf` | `alb_url`, `ecr_backend_url`, `ecr_frontend_url`, `ecs_cluster_name`, `aws_account_id` |

`DATABASE_URL` del backend apunta a `localhost:5432`: el sidecar de
Postgres corre en la misma tarea Fargate que el backend.

## Scripts (`scripts/`)

| Script | Qué hace |
|---|---|
| `deploy.sh` | Inicializa Terraform, publica ambas imágenes y aplica el plan guardado tras revisarlo. En frío prepara primero ECR y el ALB. Requiere `terraform.tfvars` completo y credenciales AWS en el entorno. |
| `push_images.sh [TAG]` | Construye las imágenes de backend/frontend y las sube a los repositorios ECR (lee las URLs desde los outputs de Terraform). Tag por defecto: `latest`. |
| `start.sh` | Enciende **todo** el cómputo de la aplicación: primero las EC2 de ChromaDB y Ollama (descubiertas por tag, sin Terraform), verificadas por HTTP; luego, solo si responden, los servicios ECS `app` y `frontend`. No termina hasta comprobar por HTTP que el backend (`/api/ready`) y el frontend responden — ver detalle abajo. |
| `stop.sh` | Apaga **todo** el cómputo en el orden inverso: primero ECS (confirmando, con una sola consulta agregada, que AMBOS servicios quedaron simultáneamente en `desired=running=pending=0`), y solo entonces las EC2 de ChromaDB/Ollama. No depende del ALB ni de `curl` en ningún punto. Los datos de Postgres (EFS) y de ChromaDB/Ollama (EBS) se conservan. |
| `export_postgres.sh` | Exporta un volcado de la base de datos Postgres en EFS. |

### Encendido y apagado seguro (`start.sh` / `stop.sh`)

Para encender desde la raíz del repositorio:

```bash
./rag/infrastructure/scripts/start.sh
```

Ejecutar ese comando en el bastion previamente encendido y con identidad
acreditada. La comprobación de contexto ocurre antes de encender recursos.
Cambiar solo las URLs en el portátil no proporciona conectividad privada.

Para apagar:

```bash
./rag/infrastructure/scripts/stop.sh
```

Ambos scripts descubren sus recursos directamente contra AWS CLI (sin leer
outputs ni state de Terraform): las EC2 de ChromaDB/Ollama por su tag
`Name` (fallan si encuentran cero o más de una coincidencia, en vez de
asumir un ID), y el clúster/servicios ECS por nombre. Son idempotentes
(seguros de ejecutar más de una vez o después de una ejecución parcial) y
terminan con código de salida `0` únicamente cuando la operación completa
fue verificada:

- **Región y clúster**: la región se resuelve como `AWS_REGION` >
  `AWS_DEFAULT_REGION` > `us-east-1` (en ese orden de precedencia); el
  clúster ECS se resuelve como `RAG_ECS_CLUSTER` > `rag-playas-prod`. Ambas
  variables son opcionales. En `start.sh`, el perfil privado exige
  `us-east-1` y `rag-playas-prod` y rechaza otros valores antes de mutar.
  `stop.sh` conserva su contrato de descubrimiento y apagado existente.
- **Identidad antes de mutar**: antes de encender o apagar nada, ambos
  scripts muestran la cuenta AWS activa, el ARN de las credenciales en uso
  y la región resuelta (vía `aws sts get-caller-identity`). Si defines
  `RAG_EXPECTED_AWS_ACCOUNT_ID` (12 dígitos), el script falla antes de
  cualquier mutación si la cuenta activa no coincide — una salvaguarda
  opcional contra ejecutar el script con las credenciales de la cuenta
  equivocada.
- `start.sh` verifica primero que el ALB exista y esté `active` (antes de
  encender nada), y no enciende ECS si ChromaDB u Ollama no responden por
  HTTP por sus IP privadas primero (evita que el backend intente arrancar con sus dependencias
  externas apagadas); no declara éxito hasta que `/api/ready` del backend y
  `/` del frontend responden a través del ALB. Es el único de los dos
  scripts que requiere `curl` y que depende del ALB.
- `stop.sh` no depende del ALB en ningún punto (debe poder apagar aunque el
  ALB esté degradado o no responda) y no requiere `curl`. No apaga las EC2
  de ChromaDB/Ollama hasta confirmar, con una sola llamada agregada a
  `describe-services` (no solo esperar `services-stable`, que no distingue
  "estable en 0" de otros fallos), que se devolvieron exactamente los dos
  servicios esperados y que **ambos** están simultáneamente en
  `desiredCount=runningCount=pendingCount=0` — que uno de los dos lo esté y
  el otro no (o que AWS devuelva menos servicios de los pedidos) se trata
  como fallo, sin apagar ninguna EC2.
- Cada `update-service` (encendido o apagado) se protege con una
  comprobación explícita e inmediata del `desiredCount` que AWS devuelve en
  la misma respuesta: si no coincide exactamente con el valor solicitado (1
  al encender, 0 al apagar) — vacío, `None` o cualquier otro valor — el
  script falla de inmediato en vez de seguir esperando un estado que nunca
  pidió.
- Cada operación mutante (`start-instances`, `stop-instances`,
  `update-service`) se marca como **intentada** justo antes de invocarla —
  no después de recibir respuesta. Esto es deliberado: si AWS llega a
  aplicar la operación y la respuesta se pierde (red, timeout), un fallo
  posterior igual se trata como **estado potencialmente parcial**, nunca
  como si no hubiera pasado nada. Ningún fallo hace rollback automático de
  lo que ya se haya intentado: si un script termina con código distinto de
  cero **después de haber intentado alguna mutación**, imprime el estado
  observable de los cuatro componentes (2 EC2 + 2 servicios ECS) y comandos
  de diagnóstico sugeridos. **La forma normal de reconciliar un estado
  potencialmente parcial es volver a ejecutar el mismo script** — cada paso
  comprueba el estado real antes de actuar, así que no repite una mutación
  innecesaria.
- Una interrupción (Ctrl+C / `SIGTERM`) es distinta de un fallo: **no**
  imprime el diagnóstico de los cuatro componentes ni hace ninguna llamada
  adicional a AWS — solo un aviso corto indicando si ya se había intentado
  alguna operación mutante antes de interrumpir (estado potencialmente
  parcial) o no. Para ver el estado real tras una interrupción, usa los
  comandos de diagnóstico del README o vuelve a ejecutar el mismo script.
- Solo usan `start-instances`/`stop-instances` sobre las EC2 (nunca
  `terminate-instances`) y `desired_count` sobre ECS: no destruyen
  Terraform, no liberan las Elastic IP, no borran EBS/EFS, no reindexan ni
  reimportan datos. Un ciclo `stop.sh` → `start.sh` conserva discos,
  identificadores, endpoints y los datos de ChromaDB/Postgres.
- Se mantiene HTTP en todo momento (el ALB de este despliegue solo expone
  `http://...`; `start.sh` falla si el DNS del ALB no está `active`, en vez
  de intentar reescribirlo a HTTPS).
- **Apagar no deja el costo en cero**: el ALB, EFS, EBS, CloudWatch y las
  direcciones Elastic IP de ChromaDB/Ollama siguen existiendo y pueden
  seguir generando costo aunque ECS y las EC2 estén apagados.

Precondiciones operativas que los scripts **no pueden verificar por sí
solos** — son responsabilidad de quien los ejecuta:

- No ejecutar `start.sh` y `stop.sh` al mismo tiempo, ni desde dos
  terminales u operadores distintos.
- No ejecutar `stop.sh` mientras un flujo autorizado (ingesta, evaluación,
  mantenimiento) esté usando ChromaDB u Ollama — estas EC2 son recursos
  compartidos por otros componentes del repositorio, y el script no tiene
  forma fiable de detectar esa actividad desde afuera.

## Despliegue en AWS

La versión estable se despliega desde `main`, con su [guía de Academy por
Session Manager](https://github.com/jpospinalo/playas/blob/main/rag/infrastructure/README.md#desplegar-desde-un-bastion).
El lanzador de la versión estable publicada lee `OPENAI_API_KEY` del entorno
o de `rag/.env`. Para su vía manual, el
[`terraform.tfvars.example` de `main`](https://github.com/jpospinalo/playas/blob/main/rag/infrastructure/terraform.tfvars.example)
documenta los valores que espera, como `postgres_password` y `jwt_secret_key`.

En `corpus`, el lanzador prepara automáticamente las referencias de Secrets
Manager y el rol `LabRole` cuando se ejecuta desde una copia limpia sin
`terraform.tfvars`. Las referencias preaprovisionadas siguen disponibles
para despliegues administrados y migraciones de datos.

### Referencias de secretos de ECS

En `terraform.tfvars`, declarar ARN base de Secrets Manager de la misma cuenta
y región que el despliegue. Los valores se aprovisionan por un canal autorizado
fuera de Terraform. Mantener el archivo con permisos restrictivos y usar solo
asignaciones escalares literales.

| Variable | Referencia esperada |
| --- | --- |
| `postgres_secret_arn`, `postgres_secret_version_id` | Un secreto JSON y su versión exacta con `POSTGRES_PASSWORD` y `DATABASE_URL`. La URL usa `postgresql+asyncpg`, usuario y base `atlas`, y `localhost:5432`. Escapar caracteres reservados de la contraseña en la URL. |
| `jwt_secret_arn` | Un secreto de texto con la clave de firma vigente. |
| `openai_api_key_secret_arn`, `openrouter_api_key_secret_arn`, `google_api_key_secret_arn` | Un secreto de texto por proveedor configurado. Se requiere al menos uno. |
| `backend_execution_role_arn` | ARN del rol de ejecución del backend. Debe acceder a ECR y logs, y leer las referencias necesarias. Para una clave KMS administrada por el equipo, autorizar el descifrado acotado. Por defecto se exige un rol dedicado. |
| `academy_lab_account_id` | ID de la cuenta AWS Academy acreditada. Al declararlo, el lanzador y Terraform exigen `arn:aws:iam::<esa-cuenta>:role/LabRole` como rol de ejecución. La cuenta debe coincidir con la sesión que despliega. Por defecto la excepción queda desactivada. |

Con un perfil administrado en Academy, fijar ambas variables en `terraform.tfvars` con el ID del
laboratorio vigente. El backend conserva `LabRole` como rol de tarea para
EFS con IAM. Si comparte el rol de ejecución, las cargas que usan ese rol
comparten sus permisos sobre las referencias. Usar secretos sintéticos para
el ensayo aislado de arranque.

Confirmar `iam:PassRole` para el ejecutor, la plataforma Fargate compatible con
campos JSON y la conectividad con Secrets Manager. El rol de aplicación conserva
los permisos necesarios para EFS y ECS Exec. Para migrar una base existente,
provisionar la misma contraseña y conservar la clave JWT y los modelos vigentes.
Cambiar `POSTGRES_PASSWORD` no cambia la contraseña SQL de un volumen ya
inicializado. Asegurar custodia del estado y de las revisiones anteriores antes
de la transición. La rotación y la retirada de los valores históricos se
gestionan por separado.

### Desplegar desde un bastion

En un lab limpio de Academy, inicia desde una copia de la rama de trabajo
publicada, con AWS CLI, Git, Python 3.11 o posterior y el complemento de
Session Manager. Usa la `vockey` del lab y la `OPENAI_API_KEY` habitual,
en el entorno o en `rag/.env`.

```bash
./scripts/deploy_bastion_ec2.sh
```

El lanzador usa la rama activa y fija su commit publicado. `DEPLOY_BRANCH`
permite exigir una rama explícita. Busca `vockey.pem` en el repositorio o en
el directorio personal. `KEY_FILE` permite indicar otra ruta.

El grupo del bastion nuevo empieza sin reglas de entrada. La clave SSH de
host se obtiene por la API autenticada de Session Manager antes de abrir
el túnel. Las credenciales de Academy necesitan `ssm:GetConnectionStatus`,
`ssm:SendCommand` con `AWS-RunShellScript`, `ssm:GetCommandInvocation` y
`ssm:StartSession` con `AWS-StartSSHSession`. `KNOWN_HOSTS_FILE` permite
usar una clave de host preacreditada. El .pem queda en el equipo local.

En el flujo automático, el lanzador verifica `LabRole` en el bastion y
comprueba que no exista un clúster ECS de ATLAS ni su volumen PostgreSQL.
Prepara tres secretos de `rag-playas/prod/` en Secrets Manager y reutiliza los
que ya existan sin rotarlos. `LabRole` debe poder crear y leer esos secretos.
Terraform recibe sus identificadores y la versión de PostgreSQL. La etapa
vectorial añade al perfil los endpoints privados del lab. ECS fija backend y
frontend por digest después de que ambas publicaciones hayan terminado.
El lanzador comprueba que `/api/ready` y `/` respondan por el ALB.

Si existe un `terraform.tfvars` local, se usa el flujo administrado de
referencias de la sección anterior. Para los modelos y el digest de PostgreSQL,
una asignación en el archivo prevalece sobre `TF_VAR_*`, incluso cuando fija
`null`. El flujo automático también conserva estos valores de `TF_VAR_*`.
Los dos flujos rechazan referencias, roles y credenciales en `TF_VAR_*` y
pines manuales de las imágenes de aplicación.

`BOOTSTRAP_ONLY=1` instala las herramientas en un lab nuevo sin preparar
secretos ni ejecutar Terraform.

#### Actualizar un lab existente

Desde una copia limpia de `corpus` cuyo commit ya esté publicado, ejecuta el
mismo comando con las credenciales vigentes de Academy.

```bash
./scripts/deploy_bastion_ec2.sh
```

Si Atlas ya existe, el lanzador enciende el bastion si está apagado y usa
Session Manager para comprobar `~/playas` y avanzar al commit publicado. La
actualización usa las referencias existentes de Secrets Manager y los estados y
`terraform.tfvars` del bastion. No solicita una clave de OpenAI ni un archivo
`.pem` y no necesita una sesión SSH. Si hay cambios versionados o falta el
bastion, el checkout, la configuración o alguno de los estados, se detiene.
La etapa vectorial verifica o carga el Gold de la versión con `--reuse-existing`.

El despliegue revisa el plan guardado antes de aplicar ese mismo archivo.
Rechaza destrucciones o reemplazos, salvo el reemplazo de las dos definiciones
de tarea ECS durante la actualización. También rechaza cambios al almacenamiento
o al montaje de PostgreSQL, y a la imagen, el comando, el usuario, las variables
o los secretos de su contenedor. Esos cambios requieren un procedimiento aparte.
En una instalación nueva permite crear los recursos.
Si ECS y la web no quedan disponibles en diez minutos, intenta una sola vuelta
a ambos digests previos y a su colección Gold, con la misma revisión del plan.
El comando termina con error aunque esa vuelta se verifique.

Después de verificar la web y la procedencia, el lanzador intenta cargar las
cuentas. Si ECS Exec no conecta en cinco minutos, una actualización termina
con una advertencia y una instalación nueva termina con error. El resumen
indica los digests, el Gold y la URL. En una actualización, también indica
dónde quedó el registro completo en el bastion.

### Desplegar desde un equipo preparado

Primero seguir el
[despliegue vectorial](../../vector-infraestructura/README.md#despliegue-con-el-script).
Ese paso verifica Gold A y prepara `rag/infrastructure/terraform.tfvars` con
los endpoints. Completar las referencias y el rol de ejecución en ese mismo
archivo y ejecutar desde la raíz en el bastion:

```bash
./rag/infrastructure/scripts/deploy.sh
```

El registro público queda cerrado por defecto. Cada despliegue completo
carga las cuentas de prueba que falten, incluidas `colaborador5`–`colaborador30`.
ECS ejecuta la carga después de estabilizarse, con la semilla del mismo
commit incluida en la imagen del backend. La carga conserva las cuentas
existentes, sus credenciales y su historial. Si se borró una cuenta de prueba,
el siguiente despliegue la vuelve a crear. Si se restaura un respaldo,
completar primero la restauración para que su contenido sea el punto de
partida de la carga.

El script usa la misma revisión automática cuando se ejecuta directamente.
La opción histórica `--auto-approve` sigue aceptándose por compatibilidad y
aplica la misma revisión del plan.

### Despliegue manual

Preparar primero Chroma y Ollama según
[infraestructura vectorial](../../vector-infraestructura/README.md#preparación-manual)
y [verificar Gold A](../../data/chroma-releases/README.md#verificar-una-colección-existente).
Crear `rag/infrastructure/terraform.tfvars` desde el ejemplo si falta y
completar las variables con los valores del entorno. Para Gold A, usar
`chroma_host` y `chroma_port` del servidor verificado, fijar
`chroma_collection = "rag_playas_gold_a_f1f52a8d992d"` y configurar
`ollama_base_url` y `ollama_embedding_model = "embeddinggemma:latest"`.
Usar los outputs privados del estado vectorial y su
`backend_vector_client_sg_id`, en la misma VPC. El grupo se añade solo a
`app`; frontend y ALB conservan sus grupos actuales. La verificación previa
debe completarse desde el bastion antes de aplicar ECS, también en esta vía
manual; no tratar `terraform apply` como comprobación del corpus.

El ejemplo parte de la raíz del repositorio y usa los nombres y la región
por defecto.

```bash
cd rag/infrastructure
terraform init
```

Si es una instalación desde cero y faltan los outputs de ECR o del ALB,
preparar solo esos recursos antes de construir las imágenes.

```bash
terraform apply -target=aws_ecr_repository.backend \
  -target=aws_ecr_repository.frontend -target=aws_lb.main
```

Publicar las dos imágenes con una etiqueta de ejecución y verificar que ECR
asocie esa etiqueta a cada digest registrado. El plan de ECS se genera
únicamente si ambas comprobaciones pasan.

```bash
release_dir="$(mktemp -d)" && (
  set -euo pipefail
  tag="deploy-$(python3 -B -c 'import uuid; print(uuid.uuid4().hex)')"
  ECS_IMAGE_RECEIPT_DIR="$release_dir" ./scripts/push_images.sh "$tag"

  verified_digest() {
    local component="$1" repo digest actual
    repo="$(terraform output -raw "ecr_${component}_url")" || return 1
    digest="$(< "${release_dir}/${component}-image-digest.txt")" || return 1
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
    actual="$(aws ecr describe-images --region us-east-1 \
      --registry-id "${repo%%.*}" --repository-name "${repo#*/}" \
      --image-ids "imageTag=${tag}" \
      --query 'imageDetails[0].imageDigest' --output text)" || return 1
    [[ "$actual" == "$digest" ]] || return 1
    printf '%s\n' "$digest"
  }

  frontend_digest="$(verified_digest frontend)"
  backend_digest="$(verified_digest backend)"
  terraform plan -out="${release_dir}/ecs.tfplan" \
    -var "backend_image_digest=${backend_digest}" \
    -var "frontend_image_digest=${frontend_digest}"
)
```

Revisar el plan y confirmar que ambas definiciones de tarea usan los digests
verificados, sin cambios ajenos al despliegue. Conservar el plan en el
directorio privado porque puede contener valores sensibles. Aplicar el plan
guardado tras aprobarlo.

```bash
terraform apply "${release_dir}/ecs.tfplan"
```

Tras el `apply`, esperar a que ECS se estabilice y cargar las cuentas faltantes
desde la nueva imagen. Confirmar que el comando devuelve `ATLAS_TEST_USERS_READY`.

```bash
cluster="$(terraform output -raw ecs_cluster_name)"
aws ecs wait services-stable --cluster "$cluster" \
  --services "${cluster}-app" "${cluster}-frontend" --region us-east-1
task="$(aws ecs list-tasks --cluster "$cluster" --service-name "${cluster}-app" \
  --desired-status RUNNING --query 'taskArns[0]' --output text --region us-east-1)"
aws ecs execute-command --cluster "$cluster" --task "$task" --container backend \
  --interactive --region us-east-1 --command "sh -c 'cd /app && exec python -B -m rag.api.seed_users'"
```

### Red privada y migraciones

8000/11434 permiten únicamente la tarea backend identificada por el grupo de
acceso y el bastion. El grupo cliente puede estar vacío antes de crear ECS o
cuando está apagado; después del arranque debe comprobarse su asociación
efectiva y la ausencia de miembros ajenos. Las reglas de todos los grupos son
acumulativas. SSH22 de los servidores vectoriales permite solo el bastion.

El lanzador `deploy.sh` publica primero el frontend y después el backend con
la misma etiqueta, nueva para cada ejecución. Aplica ECS cuando ambas
publicaciones devuelven digests válidos. Los guarda en
`frontend-image-digest.txt` y `backend-image-digest.txt` en el directorio de
evidencia que imprime al verificar Gold A.

Para migrar un laboratorio existente, no ejecutar `deploy.sh` ni el lanzador
completo: incluyen construcción de imágenes, verificaciones, restauración o
semillas que no forman parte de un ajuste de red. Preparar planes acotados,
aceptar una ventana de mantenimiento y conservar los digests efectivos de
todos los contenedores. `backend_image_digest`, `frontend_image_digest` y
`postgres_image_digest`
permiten acreditar la conservación de esos artefactos mediante referencias
inmutables.

Para una reversión manual, fijar `backend_image_digest` y
`frontend_image_digest` a los digests verificados de la revisión anterior.
Antes de ejecutar el lanzador de una entrega nueva, retirar ambos pins
manuales del archivo y del entorno. El pin de PostgreSQL se revisa por separado.
No modificar el reemplazo actual de tareas (mínimo saludable0/máximo100), ni crear dos tareas
PostgreSQL escritoras para evitar un corte. Ante reemplazos de EC2/volúmenes,
deriva de AMI o imagen distinta, detener y revisar el plan. La recuperación
debe conservar las reglas privadas, nunca reaplicar reglas abiertas antiguas.

El desarrollo local conserva `localhost` y sus variables de ejemplo; no
requiere AWS para pruebas simuladas. Un desarrollador que consulte el
laboratorio necesita la vía autorizada por bastion o un túnel explícito.
HTTPS permanece fuera de este cambio de red.

### Consultar estado y logs

Desde la raíz del repositorio, obtener la URL de ATLAS y consultar los logs.
La salida `alb_url` ya incluye el esquema HTTP.

```bash
terraform -chdir=rag/infrastructure output -raw alb_url
aws logs tail /ecs/rag-playas-prod-app --region us-east-1 --follow
aws logs tail /ecs/rag-playas-prod-frontend --region us-east-1 --follow
```

La [guía de uso de Gold A](../docs/DESPLIEGUE.md#usar-gold-a-en-atlas)
describe la consulta de comprobación para el equipo.

## Estado de Terraform en Academy

En los labs de desarrollo de Academy, los estados de ECS y de la
infraestructura vectorial son locales al bastión y desechables. Cada estado
se usa solo en el lab que lo creó y queda fuera de Git. Al renovar el lab,
el [lanzador habitual](#desplegar-desde-un-bastion) crea estados nuevos
desde una copia publicada de la rama de trabajo.

Terraform recibe referencias de Secrets Manager para las credenciales de
ECS. ECS obtiene sus valores al iniciar la tarea. Trata el estado como
información sensible porque incluye datos de la infraestructura.

Si el lab sigue activo y pierdes el bastión o su estado, el lanzador se
detiene. Recupera el bastión y los estados de ese despliegue antes de
actualizarlo.

El lab habitual también es de desarrollo. En un lab nuevo, las cuentas de
prueba se recrean desde la semilla. Para analizar historiales,
calificaciones o feedback, [exporta PostgreSQL](#exportar-postgresql)
manualmente cuando haga falta. Esa exportación se conserva por separado
del estado de Terraform.

Antes de habilitar un entorno compartido y persistente o el acceso con
cuentas reales, configura un backend remoto con bloqueo de estado y asigna
un responsable de su custodia.

## Exportar PostgreSQL

El exportador usa un bucket S3 como puente y descarga el volcado en
`data/backups/`. Desde la raíz del repositorio:

```bash
./rag/infrastructure/scripts/export_postgres.sh --bucket "nombre-del-bucket"
```

La copia permanece en S3 por defecto. La opción `--delete-remote` la retira
después de la descarga.

## Destruir la infraestructura

```bash
terraform destroy
```

> El volumen EFS de Postgres se elimina con `terraform destroy` salvo que
> se haya configurado explícitamente lo contrario — exporta los datos con
> `scripts/export_postgres.sh` antes de destruir si necesitas conservarlos.

### IP de cliente y límites en ECS

El puerto 8080 de la tarea admite únicamente el grupo del ALB. El grupo
cliente de Chroma y Ollama solo aporta identidad y debe permanecer sin
reglas propias. El backend deriva sus CIDR de confianza de las subredes IPv4
del ALB y usa exclusivamente la IP que el ALB agrega al final de
X-Forwarded-For en modo append, sin puerto. Uvicorn conserva el origen de
la conexión TCP para que la aplicación pueda verificarlo. Ante una cabecera
ausente, ambigua o inválida, se usa ese origen de conexión.

ECS aplica los límites de inicio de sesión, consultas y generación de títulos.
El login usa la combinación de correo normalizado e IP y los límites de uso
emplean el usuario autenticado. El entorno de desarrollo conserva sus valores
por defecto. Antes de activar en un lab, comprobar el modo de la cabecera,
los dos grupos de seguridad de la tarea, la revisión de ECS y el límite con
una cuenta de prueba desde dos orígenes. Si DescribeSecurityGroupRules
falla con LabRole, la verificación queda pendiente.
