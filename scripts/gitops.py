#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS_FILE = ROOT / "gitops/base/components.json"
REGISTRY_FILE = ROOT / "gitops/environments/environments.json"
TF_DIR = ROOT / "terraform/stack"
# Rendered by External Secrets in the cluster, from the keys of the target Secret.
DATABASE_URL_TEMPLATE = (
    "postgresql://{{ .DB_USER | urlquery }}:{{ .DB_PASSWORD | urlquery }}"
    "@{{ .DB_HOST }}:{{ .DB_PORT }}/{{ .DB_NAME }}"
)


def load_json(path):
    with path.open() as fh:
        return json.load(fh)


def env_dir(env):
    return ROOT / "gitops/environments" / env


def env_config(env):
    path = env_dir(env) / "environment.json"
    if not path.is_file():
        raise SystemExit(f"missing environment config: {path}")
    return load_json(path)


def components():
    return load_json(COMPONENTS_FILE)["components"]


def registered_envs():
    return load_json(REGISTRY_FILE)["environments"]


def nested_get(data, dotted):
    value = data
    for part in dotted.split("."):
        value = value[part]
    return value


def yaml_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if value == "*":
        return '"*"'
    return json.dumps(value)


def to_yaml(value, indent=0):
    pad = " " * indent
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            if isinstance(item, dict | list):
                lines.append(f"{pad}{key}:")
                lines.append(to_yaml(item, indent + 2))
            else:
                lines.append(f"{pad}{key}: {yaml_scalar(item)}")
        return "\n".join(lines)
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, dict | list):
                lines.append(f"{pad}-")
                lines.append(to_yaml(item, indent + 2))
            else:
                lines.append(f"{pad}- {yaml_scalar(item)}")
        return "\n".join(lines)
    return f"{pad}{yaml_scalar(value)}"


def write_yaml(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, list) and all(isinstance(item, dict) and "apiVersion" in item for item in data):
        path.write_text("\n---\n".join(to_yaml(item) for item in data) + "\n")
        return
    path.write_text(f"{to_yaml(data)}\n")


def app_name(env, component):
    return f"{env['name']}-{component['name']}"


def repo_path(env, path):
    if path.startswith(("values/", "manifests/")):
        return f"gitops/environments/{env['name']}/{path}"
    return path


def sync_policy(env, create_namespace=False, server_side_apply=False, respect_ignore_differences=False):
    policy = json.loads(json.dumps(env["syncPolicy"]))
    options = []
    if create_namespace:
        options.append("CreateNamespace=true")
    if server_side_apply:
        # Large CRDs do not fit in the client-side last-applied annotation.
        options.append("ServerSideApply=true")
    if respect_ignore_differences:
        # Without this, ignored fields are hidden from the diff but still overwritten on sync.
        options.append("RespectIgnoreDifferences=true")
    if options:
        policy["syncOptions"] = options
    return policy


def parameter_value(value):
    # ArgoCD accepts only strings as Helm parameter values.
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list):
        return "{" + ",".join(value) + "}"
    return value


def app_manifest(env, component):
    source = component["source"]
    namespace = env["namespaces"][component["namespaceKey"]]
    spec = {
        "project": "default",
        "destination": {
            "server": env["destinationServer"],
            "namespace": namespace,
        },
        "syncPolicy": sync_policy(
            env,
            component.get("createNamespace", False),
            component.get("serverSideApply", False),
            "ignoreDifferences" in component,
        ),
    }
    if "ignoreDifferences" in component:
        spec["ignoreDifferences"] = component["ignoreDifferences"]
    value_files = [repo_path(env, p) for p in component.get("valueFiles", [])]
    value_files += [nested_get(env, p) for p in component.get("valueFilesFromEnv", [])]
    parameters = [
        {"name": p["name"], "value": parameter_value(nested_get(env, p["valueRef"]))}
        for p in component.get("helmParametersFromEnv", [])
    ]

    if "chart" in source:
        chart_source = {
            "repoURL": source["repoURL"],
            "chart": source["chart"],
            "targetRevision": source["targetRevision"],
        }
        helm = {}
        if value_files:
            helm["valueFiles"] = [f"$values/{p}" for p in value_files]
        if parameters:
            helm["parameters"] = parameters
        if helm:
            chart_source["helm"] = helm
        spec["sources"] = [
            chart_source,
            {
                "repoURL": env["repoURL"],
                "targetRevision": env["targetRevision"],
                "ref": "values",
            },
        ]
    else:
        app_source = {
            "repoURL": env["repoURL"],
            "targetRevision": env["targetRevision"],
            "path": repo_path(env, source["path"]),
        }
        if "include" in source:
            app_source["directory"] = {"include": source["include"]}
        helm = {}
        if value_files:
            helm["valueFiles"] = value_files
        if parameters:
            helm["parameters"] = parameters
        if helm:
            app_source["helm"] = helm
        spec["source"] = app_source

    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {
            "name": app_name(env, component),
            "namespace": env["argocdNamespace"],
            "annotations": {"argocd.argoproj.io/sync-wave": str(component["wave"])},
            "finalizers": ["resources-finalizer.argocd.argoproj.io"],
        },
        "spec": spec,
    }


def root_manifest(env):
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {
            "name": f"{env['name']}-root",
            "namespace": env["argocdNamespace"],
            "finalizers": ["resources-finalizer.argocd.argoproj.io"],
        },
        "spec": {
            "project": "default",
            "source": {
                "repoURL": env["repoURL"],
                "targetRevision": env["targetRevision"],
                "path": f"gitops/environments/{env['name']}/apps",
            },
            "destination": {
                "server": env["destinationServer"],
                "namespace": env["argocdNamespace"],
            },
            "syncPolicy": sync_policy(env, True),
        },
    }


def external_secret_manifests(env):
    store_name = f"{env['name']}-aws-secretsmanager"
    return [
        {
            "apiVersion": "external-secrets.io/v1",
            "kind": "ClusterSecretStore",
            "metadata": {"name": store_name},
            "spec": {
                "provider": {
                    "aws": {
                        "service": "SecretsManager",
                        "region": env["aws"]["region"],
                        "auth": {
                            "jwt": {
                                "serviceAccountRef": {
                                    "name": "external-secrets",
                                    "namespace": env["namespaces"]["externalSecrets"],
                                }
                            }
                        },
                    }
                }
            },
        },
        {
            "apiVersion": "external-secrets.io/v1",
            "kind": "ExternalSecret",
            "metadata": {
                "name": env["exampleApp"]["secretName"],
                "namespace": env["namespaces"]["app"],
            },
            "spec": {
                # Short, so a rotated database password reaches the pods quickly.
                "refreshInterval": "1m",
                "secretStoreRef": {"name": store_name, "kind": "ClusterSecretStore"},
                "target": {
                    "name": env["exampleApp"]["secretName"],
                    "creationPolicy": "Owner",
                    "template": {"mergePolicy": "Merge", "data": {"DATABASE_URL": DATABASE_URL_TEMPLATE}},
                },
                "dataFrom": [{"extract": {"key": env["exampleApp"]["secretManagerPath"]}}],
                "data": [
                    {
                        "secretKey": "DB_PASSWORD",
                        "remoteRef": {"key": env["exampleApp"]["databaseSecretArn"], "property": "password"},
                    }
                ],
            },
        },
    ]


def karpenter_manifests(env):
    discovery = [{"tags": {"karpenter.sh/discovery": env["aws"]["clusterName"]}}]
    return [
        {
            "apiVersion": "karpenter.k8s.aws/v1",
            "kind": "EC2NodeClass",
            "metadata": {"name": "default"},
            "spec": {
                "role": env["aws"]["nodeRoleName"],
                # Pinned: with @latest every new AMI release replaces the nodes.
                "amiSelectorTerms": [{"alias": "al2023@v20261216"}],
                "subnetSelectorTerms": discovery,
                "securityGroupSelectorTerms": discovery,
            },
        },
        {
            "apiVersion": "karpenter.sh/v1",
            "kind": "NodePool",
            "metadata": {"name": "default"},
            "spec": {
                "template": {
                    "spec": {
                        "requirements": [
                            {"key": "kubernetes.io/arch", "operator": "In", "values": ["amd64"]},
                            {"key": "kubernetes.io/os", "operator": "In", "values": ["linux"]},
                            {"key": "karpenter.sh/capacity-type", "operator": "In", "values": ["on-demand"]},
                            {"key": "karpenter.k8s.aws/instance-category", "operator": "In", "values": ["c", "m", "r"]},
                            {"key": "karpenter.k8s.aws/instance-generation", "operator": "Gt", "values": ["2"]},
                        ],
                        "nodeClassRef": {"group": "karpenter.k8s.aws", "kind": "EC2NodeClass", "name": "default"},
                        "expireAfter": "720h",
                    }
                },
                # Total vCPU of all nodes Karpenter may run, so a mistake has a cost limit.
                "limits": {"cpu": "32"},
                "disruption": {
                    "consolidationPolicy": "WhenEmptyOrUnderutilized",
                    "consolidateAfter": "1m",
                },
            },
        },
    ]


def alertmanager_values(env):
    """Send warning and critical alerts to the SNS topic, which emails them."""
    return {
        # The VM operator copies this annotation to the ServiceAccount it creates.
        "spec": {
            "managedMetadata": {
                "annotations": {"eks.amazonaws.com/role-arn": env["aws"]["roles"]["alertmanager"]}
            }
        },
        "config": {
            "route": {
                "receiver": "blackhole",
                "group_by": ["alertname", "namespace"],
                "repeat_interval": "12h",
                "routes": [{"receiver": "sns", "matchers": ['severity=~"warning|critical"']}],
            },
            "receivers": [
                {"name": "blackhole"},
                {
                    "name": "sns",
                    "sns_configs": [
                        {
                            "topic_arn": env["alerts"]["snsTopicArn"],
                            "sigv4": {"region": env["aws"]["region"]},
                            "send_resolved": True,
                        }
                    ],
                },
            ],
        },
    }


def addon_values(env):
    roles = env["aws"]["roles"]
    vm_stack = {
        "grafana": {
            "serviceAccount": {
                "annotations": {"eks.amazonaws.com/role-arn": roles["grafanaCloudWatch"]}
            },
            # Read by the CloudWatch datasource in grafana-datasources.yaml.
            "env": {"AWS_REGION": env["aws"]["region"]},
        }
    }
    if env["alerts"]["email"]:
        vm_stack["alertmanager"] = alertmanager_values(env)
    return {
        "aws-load-balancer-controller-values.yaml": {
            "fullnameOverride": "aws-load-balancer-controller",
            "clusterName": env["aws"]["clusterName"],
            "region": env["aws"]["region"],
            "vpcId": env["aws"]["vpcId"],
            "serviceAccount": {
                "create": True,
                "name": "aws-load-balancer-controller",
                "annotations": {
                    "eks.amazonaws.com/role-arn": roles["awsLoadBalancerController"]
                },
            },
        },
        "karpenter-values.yaml": {
            "serviceAccount": {
                "name": "karpenter",
                "annotations": {"eks.amazonaws.com/role-arn": roles["karpenter"]},
            },
            "settings": {
                "clusterName": env["aws"]["clusterName"],
                # Terraform names the queue after the cluster.
                "interruptionQueue": env["aws"]["clusterName"],
            },
            "controller": {
                "resources": {
                    "requests": {"cpu": "250m", "memory": "512Mi"},
                    "limits": {"memory": "1Gi"},
                }
            },
        },
        "external-dns-values.yaml": {
            "fullnameOverride": "external-dns",
            "provider": {"name": "aws"},
            "serviceAccount": {
                "name": "external-dns",
                "annotations": {"eks.amazonaws.com/role-arn": roles["externalDns"]},
            },
            "env": [{"name": "AWS_DEFAULT_REGION", "value": env["aws"]["region"]}],
            "sources": ["ingress"],
            "domainFilters": [env["dns"]["zoneName"]],
            "extraArgs": [f"--zone-id-filter={env['dns']['zoneId']}"],
            # Deletes records too, but only those it created: the owner ID is in a
            # TXT record next to each one.
            "policy": "sync",
            "txtOwnerId": env["aws"]["clusterName"],
            # Reacts at once, so records are gone before destroy removes external-dns.
            "triggerLoopOnEvent": True,
        },
        "external-secrets-values.yaml": {
            "installCRDs": True,
            # The IAM role and the ClusterSecretStore use this exact name.
            "serviceAccount": {
                "name": "external-secrets",
                "annotations": {"eks.amazonaws.com/role-arn": roles["externalSecrets"]},
            },
        },
        "vm-stack-values.yaml": vm_stack,
    }


def render(env_name):
    env = env_config(env_name)
    apps_dir = env_dir(env_name) / "apps"
    if apps_dir.exists():
        shutil.rmtree(apps_dir)

    write_yaml(env_dir(env_name) / "root-app.yaml", root_manifest(env))
    enabled_components = [component for component in components() if nested_get(env, component["enabledKey"])]
    for component in enabled_components:
        write_yaml(apps_dir / f"{component['name']}.yaml", app_manifest(env, component))
    for name, values in addon_values(env).items():
        write_yaml(env_dir(env_name) / "values" / name, values)
    if env["addons"]["externalSecrets"]:
        write_yaml(
            env_dir(env_name) / "manifests/external-secrets/external-secrets.yaml",
            external_secret_manifests(env),
        )
    if env["addons"]["karpenter"]:
        write_yaml(env_dir(env_name) / "manifests/karpenter/karpenter.yaml", karpenter_manifests(env))


def write_env_config(env_name, env):
    path = env_dir(env_name) / "environment.json"
    path.write_text(json.dumps(env, indent=2) + "\n")


def terraform_output(name, tf_dir=TF_DIR):
    return subprocess.check_output(
        ["terraform", f"-chdir={tf_dir}", "output", "-raw", name],
        text=True,
    ).strip()


def apply_outputs(env, outputs):
    env["aws"]["accountId"] = outputs["alb_arn"].split(":")[4]
    env["aws"]["clusterName"] = outputs["cluster"]
    env["aws"]["region"] = outputs["region"]
    env["aws"]["vpcId"] = outputs["vpc"]
    env["aws"]["publicSubnetCidrs"] = outputs["public_cidrs"].split(",")
    env["aws"]["databaseSubnetCidrs"] = outputs["database_cidrs"].split(",")
    env["aws"]["roles"]["awsLoadBalancerController"] = outputs["alb_arn"]
    env["aws"]["roles"]["karpenter"] = outputs["karpenter_arn"]
    env["aws"]["nodeRoleName"] = outputs["node_role"]
    env["aws"]["roles"]["externalSecrets"] = outputs["eso_arn"]
    env["aws"]["roles"]["grafanaCloudWatch"] = outputs["grafana_arn"]
    env["aws"]["roles"]["alertmanager"] = outputs["alertmanager_arn"]
    env["aws"]["roles"]["externalDns"] = outputs["external_dns_arn"]
    env["dns"]["zoneName"] = outputs["zone_name"]
    env["dns"]["zoneId"] = outputs["zone_id"]
    env["exampleApp"]["host"] = outputs["app_host"]
    env["exampleApp"]["certificateArn"] = outputs["certificate_arn"]
    env["alerts"]["snsTopicArn"] = outputs["alerts_topic_arn"]
    env["exampleApp"]["image"]["repository"] = outputs["ecr_url"]
    env["exampleApp"]["secretManagerPath"] = outputs["secret_path"]
    env["exampleApp"]["databaseSecretArn"] = outputs["db_secret_arn"]
    return env


def configure_values(env_name):
    env = env_config(env_name)
    outputs = {
        "cluster": terraform_output("eks_cluster_name"),
        "vpc": terraform_output("vpc_id"),
        "public_cidrs": terraform_output("public_subnet_cidrs"),
        "database_cidrs": terraform_output("database_subnet_cidrs"),
        "alb_arn": terraform_output("alb_controller_role_arn"),
        "karpenter_arn": terraform_output("karpenter_role_arn"),
        "node_role": terraform_output("node_role_name"),
        "eso_arn": terraform_output("eso_role_arn"),
        "grafana_arn": terraform_output("grafana_cloudwatch_role_arn"),
        "external_dns_arn": terraform_output("external_dns_role_arn"),
        "zone_name": terraform_output("hosted_zone_name"),
        "zone_id": terraform_output("hosted_zone_id"),
        "app_host": terraform_output("app_domain_name"),
        "certificate_arn": terraform_output("app_certificate_arn"),
        "alertmanager_arn": terraform_output("alertmanager_role_arn"),
        "alerts_topic_arn": terraform_output("alerts_topic_arn"),
        "ecr_url": terraform_output("ecr_repository_url"),
        "secret_path": terraform_output("app_secret_name"),
        "db_secret_arn": terraform_output("rds_master_secret_arn"),
        "region": terraform_output("aws_region"),
    }
    write_env_config(env_name, apply_outputs(env, outputs))
    render(env_name)
    print(f"Updated {env_dir(env_name) / 'environment.json'} and rendered ArgoCD manifests")


def set_image_tag(env_name, tag):
    env = env_config(env_name)
    env["exampleApp"]["image"]["tag"] = tag
    write_env_config(env_name, env)
    render(env_name)
    print(f"{env_name} now points at image tag {tag}; commit and push for ArgoCD to see it")


def unresolved(value):
    if isinstance(value, dict):
        return any(unresolved(v) for v in value.values())
    if isinstance(value, list):
        return any(unresolved(v) for v in value)
    if isinstance(value, str):
        placeholders = (
            "AWS_ACCOUNT_ID",
            "AWS_REGION",
            "VPC_ID",
            "CERTIFICATE_ID",
            "HOSTED_ZONE_ID",
            "ECR_REPOSITORY_URL",
            "REPLACE_ME",
        )
        return value == "" or "<" in value or "replace-me" in value or any(p in value for p in placeholders)
    return False


def references_env(env, other):
    """Return the config paths that belong to another environment.

    Matches the environment part only, so a project called "devops-platform" is
    not mistaken for a reference to "dev".
    """
    found = []
    if nested_get(env, "aws.clusterName").endswith(f"-{other}"):
        found.append("aws.clusterName")
    if f"/{other}/" in nested_get(env, "exampleApp.secretManagerPath"):
        found.append("exampleApp.secretManagerPath")
    if f"-{other}." in nested_get(env, "exampleApp.valuesFile"):
        found.append("exampleApp.valuesFile")
    return found


def validate(env_name):
    errors = []
    env = env_config(env_name)
    if env_name not in registered_envs():
        errors.append(f"{env_name} is not registered in {REGISTRY_FILE}")

    required = [
        "repoURL",
        "targetRevision",
        "destinationServer",
        "argocdNamespace",
        "aws.accountId",
        "aws.region",
        "aws.clusterName",
        "aws.vpcId",
        "aws.publicSubnetCidrs",
        "aws.databaseSubnetCidrs",
        "aws.roles.awsLoadBalancerController",
        "aws.roles.karpenter",
        "aws.nodeRoleName",
        "aws.roles.externalSecrets",
        "aws.roles.grafanaCloudWatch",
        "aws.roles.alertmanager",
        "aws.roles.externalDns",
        "dns.zoneName",
        "dns.zoneId",
        "exampleApp.host",
        "exampleApp.certificateArn",
        "alerts.snsTopicArn",
        "namespaces.system",
        "namespaces.externalSecrets",
        "namespaces.observability",
        "namespaces.app",
        "exampleApp.valuesFile",
        "exampleApp.secretName",
        "exampleApp.secretManagerPath",
        "exampleApp.databaseSecretArn",
        "exampleApp.image.repository",
        "exampleApp.image.tag",
    ]
    for path in required:
        try:
            value = nested_get(env, path)
        except KeyError:
            value = None
        if value in (None, "", []):
            errors.append(f"missing required value: {path}")

    # ECR repositories are created with IMMUTABLE tags, so a moving tag cannot be
    # re-pushed and ArgoCD could never tell one rollout from the next.
    if env.get("exampleApp", {}).get("image", {}).get("tag") == "latest":
        errors.append("exampleApp.image.tag must be an explicit version, not latest")

    env_words = set(registered_envs()) | {"dev", "staging", "production"}
    for other in sorted(env_words - {env_name}):
        for path in references_env(env, other):
            errors.append(f"{env_name} references {other}: {path}={nested_get(env, path)}")

    if env_name == "production":
        if env["syncPolicy"].get("automated", {}).get("prune", False):
            errors.append("production must not enable automated prune by default")
        if env["aws"].get("accountId") in ("", "AWS_ACCOUNT_ID"):
            errors.append("production must set a real aws.accountId")

    app_names = set()
    enabled_components = [component for component in components() if nested_get(env, component["enabledKey"])]
    for component in enabled_components:
        name = app_name(env, component)
        if name in app_names:
            errors.append(f"duplicate ArgoCD Application name: {name}")
        app_names.add(name)

        rendered = env_dir(env_name) / "apps" / f"{component['name']}.yaml"
        if not rendered.is_file():
            errors.append(f"missing rendered Application: {rendered}")
        else:
            text = rendered.read_text()
            expected_ns = env["namespaces"][component["namespaceKey"]]
            if f"name: {json.dumps(name)}" not in text:
                errors.append(f"Application name mismatch in {rendered}")
            if f"namespace: {json.dumps(expected_ns)}" not in text:
                errors.append(f"namespace mismatch in {rendered}: expected {expected_ns}")

        source = component["source"]
        if "path" in source:
            path = repo_path(env, source["path"])
            if not (ROOT / path).exists():
                errors.append(f"invalid source path for {component['name']}: {path}")
        for value_file in component.get("valueFiles", []):
            path = repo_path(env, value_file).removeprefix("../../")
            if not (ROOT / path).is_file():
                errors.append(f"invalid Helm values file for {component['name']}: {path}")
        for value_ref in component.get("valueFilesFromEnv", []):
            path = nested_get(env, value_ref)
            if not (ROOT / "gitops/apps/example-app/chart" / path).is_file():
                errors.append(f"invalid env Helm values file for {component['name']}: {path}")

    if unresolved(env):
        errors.append(f"unresolved placeholder in {env_dir(env_name) / 'environment.json'}")

    root_app = env_dir(env_name) / "root-app.yaml"
    if not root_app.is_file():
        errors.append(f"missing rendered root Application: {root_app}")

    if errors:
        raise SystemExit("\n".join(errors))
    print(f"GitOps validation OK for {env_name}")


def main():
    commands = {"render", "validate", "configure-values", "set-image-tag"}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        raise SystemExit("usage: scripts/gitops.py render|validate|configure-values|set-image-tag [env] [tag]")
    env_name = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("ENV", "dev")
    if sys.argv[1] == "render":
        render(env_name)
    elif sys.argv[1] == "validate":
        validate(env_name)
    elif sys.argv[1] == "configure-values":
        configure_values(env_name)
    else:
        if len(sys.argv) < 4:
            raise SystemExit("usage: scripts/gitops.py set-image-tag <env> <tag>")
        set_image_tag(env_name, sys.argv[3])


if __name__ == "__main__":
    main()
