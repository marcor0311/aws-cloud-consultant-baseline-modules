"""Provisioning fixtures for the API Gateway and EKS catalog profiles."""

from http.client import HTTPSConnection
import json
import ssl
from urllib.parse import urlsplit

from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from botocore.exceptions import ClientError

from emulator.cases import ACCOUNT, REGION, TAG_VALUES, create_key, create_logs_key, require, zip_handler
from emulator.platform_cases import network

PROVISIONING_PROFILES = {
    "api-gateway/iam", "api-gateway/jwt", "eks/standard", "eks/scaled",
}
LIMITATIONS = {
    "api-gateway": "El perfil jwt comprueba la configuración del autorizador del ejemplo. La prueba HTTP con credenciales JWT locales es independiente.",
    "eks": "Se comprueba el clúster y la capacidad del grupo de nodos en la API de EKS. La programación y ejecución de pods queda fuera de esta prueba.",
}
FIXTURE_NAME = "baseline-emulator-fixture"


def create_role(emulator, name, principal, policies=()):
    iam = emulator.client("iam")
    trust = {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": principal, "Action": "sts:AssumeRole"}],
    }
    role = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]
    for policy in policies:
        iam.attach_role_policy(RoleName=name, PolicyArn=f"arn:aws:iam::aws:policy/{policy}")
    return role["Arn"]


def prepare_api_gateway(directory, emulator):
    handler = directory / "handler.py"
    handler.write_text(
        'def main(event, context):\n'
        '    return {"statusCode": 200, "body": "fixture"}\n',
        encoding="utf-8",
    )
    archive = directory / "function.zip"
    zip_handler(handler, archive)
    function = emulator.client("lambda").create_function(
        FunctionName=FIXTURE_NAME, Runtime="python3.12", Handler="handler.main",
        Role=create_role(emulator, FIXTURE_NAME, {"Service": "lambda.amazonaws.com"}),
        Code={"ZipFile": archive.read_bytes()},
    )
    return {
        "lambda_function_arn": function["FunctionArn"],
        "log_kms_key_arn": create_logs_key(emulator, f"/aws/apigateway/{FIXTURE_NAME}/default"),
    }


def prepare_eks(emulator):
    vpc, subnets = network(emulator, public=False)
    return {
        "kubernetes_version": "1.36",
        "vpc_id": vpc,
        "private_subnet_ids": subnets,
        "iam_role_arns": {
            "cluster": create_role(
                emulator, f"{FIXTURE_NAME}-cluster", {"Service": "eks.amazonaws.com"},
                ("AmazonEKSClusterPolicy",),
            ),
            "nodes": create_role(
                emulator, f"{FIXTURE_NAME}-nodes", {"Service": "ec2.amazonaws.com"},
                ("AmazonEKSWorkerNodePolicy", "AmazonEC2ContainerRegistryPullOnly"),
            ),
            "administrator": create_role(
                emulator, f"{FIXTURE_NAME}-admin", {"AWS": f"arn:aws:iam::{ACCOUNT}:root"},
            ),
        },
        "kms_key_arns": {
            "secrets": create_key(emulator),
            "logs": create_logs_key(emulator, f"/aws/eks/{FIXTURE_NAME}/cluster"),
        },
    }


def prepare_provisioning(module, directory, emulator):
    dependencies = prepare_api_gateway(directory, emulator) if module == "api-gateway" else prepare_eks(emulator)
    return {"aws_region": REGION, "name": FIXTURE_NAME, "tags": TAG_VALUES, **dependencies}


def check_api_gateway(profile, emulator, variables):
    client = emulator.client("apigatewayv2")
    apis = [api for api in client.get_apis()["Items"] if api["Name"] == variables["name"]]
    require(len(apis) == 1 and apis[0]["ProtocolType"] == "HTTP", "Se esperaba una única API HTTP.")
    api_id = apis[0]["ApiId"]
    routes = client.get_routes(ApiId=api_id)["Items"]
    route_keys = {route["RouteKey"] for route in routes}
    require(route_keys == {"GET /items", "POST /items"}, f"Rutas HTTP inesperadas: {route_keys}")
    mode = "JWT" if profile == "jwt" else "AWS_IAM"
    require({route["AuthorizationType"] for route in routes} == {mode}, f"Se esperaba autorización {mode}.")
    integrations = client.get_integrations(ApiId=api_id)["Items"]
    require(len(integrations) == 1, "Se esperaba una única integración Lambda.")
    integration = integrations[0]
    require(
        integration["IntegrationType"] == "AWS_PROXY"
        and variables["lambda_function_arn"] in integration["IntegrationUri"]
        and {route["Target"] for route in routes} == {f"integrations/{integration['IntegrationId']}"},
        "Las rutas no apuntan a la integración Lambda del fixture.",
    )
    if mode == "JWT":
        authorizers = client.get_authorizers(ApiId=api_id)["Items"]
        require(len(authorizers) == 1, "Se esperaba un único autorizador JWT.")
        authorizer = authorizers[0]
        require(
            authorizer["AuthorizerType"] == "JWT"
            and authorizer["JwtConfiguration"] == {
                "Audience": ["consulting-api"], "Issuer": "https://identity.example.com",
            }
            and all(
                route.get("AuthorizerId") == authorizer["AuthorizerId"]
                and route.get("AuthorizationScopes") == ["items:read"]
                for route in routes
            ),
            "Configuración JWT inesperada.",
        )
    return {
        "api_id": api_id,
        "routes": sorted(route_keys),
        "authorization_configuration": mode,
        "lambda_integration": "configured",
    }


def check_iam_http(emulator, api_id):
    endpoint = urlsplit(emulator.endpoint)
    path = f"/_aws/execute-api/{api_id}/items"
    tls = ssl.create_default_context(cafile=emulator.env["AWS_CA_BUNDLE"])
    request = AWSRequest(method="GET", url=emulator.endpoint + path)
    SigV4Auth(Credentials(*emulator.keys), "execute-api", REGION).add_auth(request)
    connection = HTTPSConnection(endpoint.hostname, endpoint.port, context=tls, timeout=10)
    try:
        connection.request("GET", path)
        unsigned = connection.getresponse()
        unsigned.read()
        require(unsigned.status == 403, f"Se esperaba HTTP 403 sin firma; se obtuvo {unsigned.status}.")

        connection.request("GET", path, headers=dict(request.headers))
        signed = connection.getresponse()
        body = signed.read().decode("utf-8", errors="replace")
        require(signed.status == 200 and body == "fixture", f"HTTP con SigV4 devolvió {signed.status}: {body}")
    finally:
        connection.close()
    return {"unsigned_http_status": unsigned.status, "sigv4_http_status": signed.status, "lambda_response": body}


def check_eks(profile, emulator, variables):
    client = emulator.client("eks")
    name = variables["name"]
    cluster = client.describe_cluster(name=name)["cluster"]
    groups = client.list_nodegroups(clusterName=name)["nodegroups"]
    require(cluster["status"] == "ACTIVE" and len(groups) == 1, "Se esperaba un clúster activo con un grupo de nodos.")
    group = client.describe_nodegroup(clusterName=name, nodegroupName=groups[0])["nodegroup"]
    require(group["status"] == "ACTIVE", "El grupo de nodos no está activo.")
    expected = (
        {"minSize": 3, "desiredSize": 3, "maxSize": 6} if profile == "scaled"
        else {"minSize": 2, "desiredSize": 2, "maxSize": 4}
    )
    require(group["scalingConfig"] == expected, f"Capacidad del grupo de nodos inesperada: {group['scalingConfig']}")
    return {"cluster_and_node_group": "active", "scaling": group["scalingConfig"]}


def prepare_destroy_eks(emulator, name):
    client = emulator.client("eks")
    try:
        cluster = client.describe_cluster(name=name)["cluster"]
    except ClientError as error:
        if error.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        return "el clúster del fixture no existe"
    if not cluster.get("deletionProtection"):
        return "el clúster del fixture ya admite eliminación"
    client.update_cluster_config(name=name, deletionProtection=False)
    client.get_waiter("cluster_active").wait(name=name, WaiterConfig={"Delay": 2, "MaxAttempts": 40})
    return "protección contra eliminación desactivada en el clúster efímero"
