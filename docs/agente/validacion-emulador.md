# Validación local con AWS Emulator

La CI y la skill `validate-baseline-emulator` ejecutan plan, apply, una comprobación y destroy de cada perfil afectado contra [AWS Emulator](https://docs.aws.amazon.com/emulator/latest/userguide/getting-started-agent.html) 1.0.385, fijado en `scripts/emulator/Dockerfile`. Requiere Docker, Terraform 1.14.8 y Python 3.10 o superior.

Cada perfil activo del catálogo debe pasar ese ciclo con la versión fijada. El reporte identifica las operaciones que se comprobaron para el perfil.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r scripts/requirements-baseline.txt
docker build --platform linux/amd64 -t baseline-poc-aws-emulator:1.0.385 scripts/emulator
.venv/bin/python scripts/test_emulator.py --case s3/default --evidence reports/s3-default.json
```

## Cobertura

| Módulo | Comprobación | Estado |
| --- | --- | --- |
| S3 | Funcional (objetos, cifrado, etiquetas) | Pasa |
| DynamoDB | Funcional (lectura y escritura) | Pasa |
| CloudFront | Convergencia del estado Terraform | Pasa |
| API Gateway | Aprovisionamiento y convergencia en `iam` y `jwt`. Verifica las dos rutas, la integración Lambda y la configuración IAM o JWT. | Incluido en CI. `iam` también comprueba HTTP con SigV4. `jwt` tiene una prueba local aparte con un emisor Cognito emulado. |
| EKS | Aprovisionamiento y convergencia en `standard` y `scaled`. Verifica clúster y grupo de nodos activos, capacidad 2/2/4 y 3/3/6 (mínima/deseada/máxima). | Incluido en CI. La API Kubernetes reportó pods en `Running` en la prueba local. La ejecución del comando queda sin verificar. |
| VPC | Funcional (subredes, NAT, endpoints, grupo por defecto cerrado, Flow Logs) | Pasa |
| ALB | Funcional (listeners HTTPS y redirección, grupo de destinos) | Pasa con grupo de seguridad del fixture* |
| ECR | Funcional (inmutabilidad, escaneo, ciclo de vida) | Pasa |
| ECS Fargate | Funcional (servicio privado, reversión, definición de tarea) | Pasa con grupo de seguridad del fixture* |
| RDS PostgreSQL | Funcional (cifrado, TLS obligatorio, secreto maestro), ambos perfiles | Pasa con grupo de seguridad del fixture* |
| SNS | Funcional (publicación y entrega en bruto a dos colas) | Pasa; la denegación sin TLS se verifica en la política** |
| EventBridge | Funcional (enrutamiento por patrón, DLQ, archivo) | Pasa |
| Step Functions | Funcional (ejecución aceptada y rechazada) | Pasa |
| Cognito | Funcional (política de contraseñas, cliente público, alta por administrador) | Pasa |
| SQS | `standard` y `standard-kms` comprueban cifrado, política TLS, envío, recepción, borrado y entrega a la DLQ. `standard` también comprueba la notificación de S3 y el rechazo de un bucket no autorizado. | Ambos perfiles incluidos en CI. |

\* Al crear un `aws_security_group`, el proveedor revoca la salida por defecto con puertos `0` y protocolo `-1`. AWS ignora los puertos con ese protocolo, pero el emulador 1.0.385 responde `InvalidPermission.NotFound`. Estos módulos aceptan `security_group_ids` y el caso del emulador pasa un grupo creado por API. La creación del grupo propio y sus reglas quedan cubiertas por las pruebas simuladas.

\*\* El emulador evalúa `aws:SecureTransport` como falso en SNS aunque la llamada use HTTPS. La prueba verifica la denegación, la retira solo dentro del emulador para probar la entrega y restaura la política.

Los fixtures de API Gateway crean Lambda y KMS por API en el mismo emulador. Los de EKS crean su VPC, subredes privadas, roles y claves KMS. El runner comprueba la convergencia y registra el resultado en el paso JSON `provisioning`. Para ejecutar `destroy`, desactiva por API la protección contra eliminación del clúster efímero después de la comprobación.

Los reportes de CI se publican como artefactos `aws-emulator-<índice>` con el archivo `reports/emulator.json`. Los reportes del cambio de SQS están en `reports/emulator/sqs-tls/`. La evidencia del diagnóstico inicial se conserva en `reports/emulator/targeted/` y `reports/emulator/followup/`.

El `500 Internal Server Error` de API Gateway provenía del permiso de Lambda. El proveedor de Terraform omitía la consulta del ID de cuenta y producía un ARN de origen con ese campo vacío. El runner habilita la consulta del ID de cuenta para estos perfiles, con los endpoints locales del emulador. En `iam`, el paso `http_invocation` comprueba `403` sin firma y `200` con SigV4 y la respuesta esperada de Lambda.

El ejemplo `jwt` conserva su emisor externo. Una prueba separada en el emulador creó un usuario y un cliente Cognito, obtuvo un token de acceso y actualizó temporalmente el autorizador y los scopes de las rutas de prueba. La API respondió `401` sin token, `403` si el token carecía del scope exigido y `200` cuando emisor, audiencia y scope coincidían. Los JSON de comparación están en `reports/emulator/followup/`.

La prueba local de EKS usó el endpoint Kubernetes anunciado por cada clúster desde el interior del contenedor. La API aceptó la creación del pod (`201`), lo asignó a un nodo y reportó `Running`. La consulta de logs devolvió `405 MethodNotAllowed`. Los archivos `eks-*.runtime.json` contienen las respuestas.

En la comparación con 1.0.918, `eks/scaled` reportó `Succeeded` con código de salida `0` para una orden de shell compatible y `Failed` con código `7` para `exit 7`. Un ejecutable fuera del catálogo del emulador devolvió `StartError`. AWS Emulator interpreta un conjunto acotado de órdenes en memoria. La prueba de una imagen con su proceso real sigue pendiente. [Código de ejecución de pods en 1.0.918](https://github.com/aws/aws-emulator/blob/v1.0.918/services/service-com-amazonaws-eks-awswesleyfrontend/src/state/kubernetes_container_run.rs)

La política anterior de SQS devolvía `403 AccessDenied` por HTTPS tanto en 1.0.385 como en 1.0.918. El evaluador de SQS admite `aws:SecureTransport`, `aws:SourceArn` y `aws:SourceAccount`. La política actual utiliza esas claves para denegar tráfico sin TLS que carece de contexto de origen. Cuando hay un productor S3, la denegación de la cola principal cubre a los clientes de la cuenta propietaria. S3 conserva su permiso de publicación limitado al bucket y la cuenta configurados. [Evaluador SQS de 1.0.918](https://github.com/aws/aws-emulator/blob/v1.0.918/services/service-com-amazonaws-sqs-amazonsqs/src/state/authorization.rs#L158-L192)

Adjunta al PR la evidencia JSON de cada caso, con la versión del emulador y sus `limitations`. El emulador usa una sola cuenta y región en memoria; los resultados de IAM y KMS no demuestran la aplicación de políticas en AWS.

## Composición SQS → Lambda retirada

El PoC integrado salió del catálogo ejecutable. El runner rechaza su identificador antes de iniciar Docker y la selección de CI rechaza las referencias directas de un mapeo Lambda a una cola del módulo de línea base SQS en los ejemplos Terraform. Los perfiles de SQS y el perfil Lambda `sqs-standard` con cola de prueba independiente siguen en la matriz. [Diagrama histórico del PoC](../../diagrams/baseline-poc-eventos.yaml)

El `apply` histórico del PoC agotó 240 segundos y `destroy` eliminó sus 20 recursos. La reproducción aislada recibió `InvalidParameterValueException: The function execution role does not have permissions to call ReceiveMessage on SQS` en `CreateEventSourceMapping`. Una cola de control con los mismos permisos IAM llegó a `Enabled`. Los reportes `poc-emulator.json` y `poc-mapping-diagnostic.json` quedan en `reports/emulator/sqs-tls/`.

En un PR, el selector compara HEAD con su ancestro común con la rama base. Selecciona los perfiles nuevos o afectados y los ejemplos que referencien directamente el módulo. Un retiro con referencias activas falla en la selección. Las referencias Git a un SHA previo siguen fijadas a ese catálogo histórico. Un cambio compartido de validación incluye S3 y DynamoDB como muestra. Una ejecución manual del workflow selecciona el catálogo completo. El check **Validación de baselines** conserva el resultado de cada etapa.

El publicador recibe el contexto de LangGraph mediante un JSON con la clave `architect`. Antes de ejecutar el publicador, confirma la revisión independiente, valida los perfiles y publica la referencia de la rama. El comando comprueba el SHA remoto, vincula el PR con el issue abierto y verifica la asignación y la solicitud de revisión. Al reintentar, recupera el PR de la misma rama.
