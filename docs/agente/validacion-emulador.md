# Validación local con AWS Emulator

El agente de validación instala la skill de AWS y prepara la imagen local. El proveedor AWS, sus endpoints, el estado temporal y las credenciales de prueba pertenecen a la configuración consumidora de la comprobación. La versión fijada en el Dockerfile coincide con la del piloto del proyecto. [Issue #19](https://github.com/marcor0311/aws-cloud-consultant-agent/issues/19) · [PR #47](https://github.com/marcor0311/aws-cloud-consultant-agent/pull/47) · [Skill oficial](https://docs.aws.amazon.com/emulator/latest/userguide/getting-started-agent.html)

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r scripts/requirements-baseline.txt
docker build --platform linux/amd64 -t baseline-poc-aws-emulator:1.0.385 scripts/emulator
.venv/bin/python scripts/test_emulator.py --case s3/default --evidence reports/s3-default.json
```

Para validar el PoC, coloca S3, DynamoDB, KMS, SQS, Lambda, CloudWatch Logs e IAM en el mismo árbol, cada uno en su revisión candidata. La composición es una prueba temporal en `examples/poc-emulator`. [Diagrama AWS](../../diagrams/baseline-poc-eventos.yaml)

```sh
.venv/bin/python scripts/test_emulator.py --case poc --evidence reports/poc-emulator.json
```

En un PR, el selector compara HEAD con su ancestro común con la rama base. Selecciona los perfiles nuevos o afectados y los ejemplos que referencien directamente el módulo. Un retiro con referencias activas falla en la selección. Las referencias Git a un SHA previo siguen fijadas a ese catálogo histórico. Un cambio compartido de validación incluye S3 y DynamoDB como muestra. Una ejecución manual del workflow selecciona el catálogo completo. El check **Validación de baselines** conserva el resultado de cada etapa, incluidos los casos donde el emulador no aplica.

Adjunta a cada PR el resultado del ciclo Terraform y de la consulta funcional, junto con la versión y los límites observados. La evidencia de IAM cubre el aprovisionamiento del rol y su política y tiene alcance de emulador.

El publicador recibe el contexto de LangGraph mediante un JSON con la clave `architect`. Antes de ejecutar el publicador, confirma la revisión independiente, valida los perfiles y publica la referencia de la rama. El comando comprueba el SHA remoto, vincula el PR con el issue abierto y verifica la asignación y la solicitud de revisión. Al reintentar, recupera el PR de la misma rama.
