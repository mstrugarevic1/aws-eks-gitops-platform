"""Tests for scripts/gitops.py.

These run without AWS, without a cluster, and without writing to the repository:
rendering to disk is covered by `make check`, which renders every environment and
fails if the committed output changes.
"""

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import gitops  # noqa: E402


def env_fixture(name="dev"):
    """A real committed environment with placeholders resolved."""
    env = copy.deepcopy(gitops.env_config(name))
    env["aws"]["accountId"] = "123456789012"
    env["aws"]["vpcId"] = "vpc-0123456789abcdef0"
    for role, arn in env["aws"]["roles"].items():
        env["aws"]["roles"][role] = arn.replace("AWS_ACCOUNT_ID", "123456789012")
    env["exampleApp"]["image"]["repository"] = "123456789012.dkr.ecr.us-east-1.amazonaws.com/my-platform-dev"
    return env


def component(name):
    for item in gitops.components():
        if item["name"] == name:
            return item
    raise AssertionError(f"no such component: {name}")


class RegistryTest(unittest.TestCase):
    def test_every_registered_environment_has_a_config(self):
        for name in gitops.registered_envs():
            self.assertIn("name", gitops.env_config(name))

    def test_registered_environment_name_matches_directory(self):
        for name in gitops.registered_envs():
            self.assertEqual(gitops.env_config(name)["name"], name)

    def test_unknown_environment_fails_clearly(self):
        with self.assertRaises(SystemExit):
            gitops.env_config("does-not-exist")


class ComponentToggleTest(unittest.TestCase):
    def enabled_names(self, env):
        return [c["name"] for c in gitops.components() if gitops.nested_get(env, c["enabledKey"])]

    def test_disabling_an_addon_drops_its_components(self):
        env = env_fixture()
        env["addons"]["observability"] = False
        names = self.enabled_names(env)
        self.assertNotIn("observability-vm-stack", names)
        self.assertNotIn("observability-loki", names)
        self.assertIn("metrics-server", names)

    def test_disabling_the_example_app_drops_only_the_app(self):
        env = env_fixture()
        env["apps"]["exampleApp"] = False
        names = self.enabled_names(env)
        self.assertNotIn("example-app", names)
        self.assertIn("external-secrets", names)


class ManifestTest(unittest.TestCase):
    def test_application_name_is_environment_prefixed(self):
        env = env_fixture()
        self.assertEqual(gitops.app_name(env, component("metrics-server")), "dev-metrics-server")

    def test_namespace_comes_from_the_environment_mapping(self):
        env = env_fixture()
        manifest = gitops.app_manifest(env, component("external-secrets"))
        self.assertEqual(manifest["spec"]["destination"]["namespace"], env["namespaces"]["externalSecrets"])

    def test_namespace_creation_is_requested_only_where_declared(self):
        env = env_fixture()
        with_ns = gitops.app_manifest(env, component("external-secrets"))
        without_ns = gitops.app_manifest(env, component("metrics-server"))
        self.assertIn("CreateNamespace=true", with_ns["spec"]["syncPolicy"]["syncOptions"])
        self.assertNotIn("syncOptions", without_ns["spec"]["syncPolicy"])

    def test_components_that_install_crds_use_server_side_apply(self):
        env = env_fixture()
        for name in (
            "aws-load-balancer-controller",
            "external-secrets",
            "observability-vm-stack",
            "observability-alloy",
        ):
            manifest = gitops.app_manifest(env, component(name))
            self.assertIn("ServerSideApply=true", manifest["spec"]["syncPolicy"]["syncOptions"], name)

    def test_generated_webhook_certs_are_not_overwritten_on_sync(self):
        env = env_fixture()
        for name in ("aws-load-balancer-controller", "observability-vm-stack"):
            spec = gitops.app_manifest(env, component(name))["spec"]
            self.assertIn("RespectIgnoreDifferences=true", spec["syncPolicy"]["syncOptions"], name)
            self.assertIn("Secret", [d["kind"] for d in spec["ignoreDifferences"]], name)

    def test_helm_chart_component_pins_a_target_revision(self):
        env = env_fixture()
        manifest = gitops.app_manifest(env, component("metrics-server"))
        chart = manifest["spec"]["sources"][0]
        self.assertTrue(chart["targetRevision"])
        self.assertNotIn(chart["targetRevision"], ("", "*", "latest"))

    def test_image_is_passed_as_a_helm_parameter(self):
        env = env_fixture()
        manifest = gitops.app_manifest(env, component("example-app"))
        parameters = {p["name"]: p["value"] for p in manifest["spec"]["source"]["helm"]["parameters"]}
        self.assertEqual(parameters["image.repository"], env["exampleApp"]["image"]["repository"])
        self.assertEqual(parameters["image.tag"], env["exampleApp"]["image"]["tag"])

    def test_karpenter_nodes_come_after_karpenter_and_before_the_rest(self):
        waves = {c["name"]: c["wave"] for c in gitops.components()}
        others = [w for name, w in waves.items() if not name.startswith("karpenter")]
        self.assertLess(waves["karpenter"], waves["karpenter-nodes"])
        self.assertLess(waves["karpenter-nodes"], min(others))

    def test_lists_become_helm_list_parameters(self):
        self.assertEqual(gitops.parameter_value(["10.0.1.0/24", "10.0.2.0/24"]), "{10.0.1.0/24,10.0.2.0/24}")

    def test_app_metrics_follow_the_observability_addon(self):
        env = env_fixture()
        for enabled, expected in ((True, "true"), (False, "false")):
            env["addons"]["observability"] = enabled
            manifest = gitops.app_manifest(env, component("example-app"))
            parameters = {p["name"]: p["value"] for p in manifest["spec"]["source"]["helm"]["parameters"]}
            self.assertEqual(parameters["metrics.enabled"], expected)

    def test_root_application_points_at_the_rendered_apps_directory(self):
        env = env_fixture()
        root = gitops.root_manifest(env)
        self.assertEqual(root["metadata"]["name"], "dev-root")
        self.assertEqual(root["spec"]["source"]["path"], "gitops/environments/dev/apps")
        self.assertEqual(root["spec"]["source"]["repoURL"], env["repoURL"])


class AlertsTest(unittest.TestCase):
    def test_alert_emails_are_off_by_default(self):
        for name in gitops.registered_envs():
            values = gitops.addon_values(gitops.env_config(name))["vm-stack-values.yaml"]
            self.assertNotIn("alertmanager", values, name)

    def test_enabled_alert_emails_go_to_the_sns_topic(self):
        env = env_fixture()
        env["alerts"]["email"] = True
        config = gitops.addon_values(env)["vm-stack-values.yaml"]["alertmanager"]["config"]
        receivers = {r["name"]: r for r in config["receivers"]}
        target = config["route"]["routes"][0]["receiver"]
        self.assertEqual(receivers[target]["sns_configs"][0]["topic_arn"], env["alerts"]["snsTopicArn"])


class SecretTest(unittest.TestCase):
    def test_external_secret_uses_the_configured_secrets_manager_path(self):
        env = env_fixture()
        manifests = gitops.external_secret_manifests(env)
        external_secret = next(m for m in manifests if m["kind"] == "ExternalSecret")
        self.assertEqual(
            external_secret["spec"]["dataFrom"][0]["extract"]["key"],
            env["exampleApp"]["secretManagerPath"],
        )

    def test_database_password_comes_from_the_rds_secret(self):
        env = env_fixture()
        external_secret = next(m for m in gitops.external_secret_manifests(env) if m["kind"] == "ExternalSecret")
        password = external_secret["spec"]["data"][0]
        self.assertEqual(password["secretKey"], "DB_PASSWORD")
        self.assertEqual(password["remoteRef"]["key"], env["exampleApp"]["databaseSecretArn"])

    def test_secrets_manager_path_is_project_and_environment_scoped(self):
        for name in gitops.registered_envs():
            path = gitops.env_config(name)["exampleApp"]["secretManagerPath"]
            self.assertTrue(path.endswith(f"/{name}/example-app"), path)

    def test_kubernetes_secret_name_matches_the_chart(self):
        env = env_fixture()
        manifests = gitops.external_secret_manifests(env)
        external_secret = next(m for m in manifests if m["kind"] == "ExternalSecret")
        self.assertEqual(external_secret["spec"]["target"]["name"], env["exampleApp"]["secretName"])

    def test_secret_store_lives_in_the_application_namespace(self):
        env = env_fixture()
        manifests = gitops.external_secret_manifests(env)
        external_secret = next(m for m in manifests if m["kind"] == "ExternalSecret")
        self.assertEqual(external_secret["metadata"]["namespace"], env["namespaces"]["app"])


class ConfigureValuesTest(unittest.TestCase):
    def test_terraform_outputs_update_environment_config(self):
        env = env_fixture()
        outputs = {
            "cluster": "my-platform-dev",
            "vpc": "vpc-abc123",
            "public_cidrs": "10.0.1.0/24,10.0.2.0/24",
            "database_cidrs": "10.0.21.0/24",
            "alb_arn": "arn:aws:iam::123456789012:role/alb",
            "karpenter_arn": "arn:aws:iam::123456789012:role/karpenter",
            "node_role": "my-platform-dev-eks-node",
            "eso_arn": "arn:aws:iam::123456789012:role/eso",
            "grafana_arn": "arn:aws:iam::123456789012:role/grafana",
            "external_dns_arn": "arn:aws:iam::123456789012:role/external-dns",
            "zone_name": "example.com",
            "zone_id": "Z123",
            "app_host": "app.dev.example.com",
            "certificate_arn": "arn:aws:acm:us-east-1:123456789012:certificate/abc",
            "alertmanager_arn": "arn:aws:iam::123456789012:role/alertmanager",
            "alerts_topic_arn": "arn:aws:sns:us-east-1:123456789012:my-platform-dev-alerts",
            "ecr_url": "123456789012.dkr.ecr.us-east-1.amazonaws.com/my-platform-dev/example-app",
            "secret_path": "my-platform/dev/example-app",
            "db_secret_arn": "arn:aws:secretsmanager:us-east-1:123456789012:secret:rds!db-abc",
            "region": "us-east-1",
        }

        updated = gitops.apply_outputs(env, outputs)

        self.assertEqual(updated["aws"]["accountId"], "123456789012")
        self.assertEqual(updated["aws"]["vpcId"], "vpc-abc123")
        self.assertEqual(updated["aws"]["publicSubnetCidrs"], ["10.0.1.0/24", "10.0.2.0/24"])
        self.assertEqual(updated["aws"]["databaseSubnetCidrs"], ["10.0.21.0/24"])
        self.assertEqual(updated["aws"]["roles"]["externalSecrets"], outputs["eso_arn"])
        self.assertEqual(updated["exampleApp"]["image"]["repository"], outputs["ecr_url"])
        self.assertEqual(updated["exampleApp"]["secretManagerPath"], outputs["secret_path"])
        self.assertEqual(updated["exampleApp"]["databaseSecretArn"], outputs["db_secret_arn"])
        self.assertEqual(updated["exampleApp"]["host"], outputs["app_host"])
        self.assertEqual(updated["dns"]["zoneId"], outputs["zone_id"])


class ExternalSecretsTest(unittest.TestCase):
    def test_store_uses_the_service_account_of_the_chart(self):
        env = env_fixture()
        account = gitops.addon_values(env)["external-secrets-values.yaml"]["serviceAccount"]["name"]
        store = next(m for m in gitops.external_secret_manifests(env) if m["kind"] == "ClusterSecretStore")
        self.assertEqual(store["spec"]["provider"]["aws"]["auth"]["jwt"]["serviceAccountRef"]["name"], account)


class UnresolvedTest(unittest.TestCase):
    def test_placeholders_are_detected(self):
        for value in (
            "AWS_ACCOUNT_ID",
            "arn:aws:iam::AWS_ACCOUNT_ID:role/x",
            "ECR_REPOSITORY_URL",
            "REPLACE_ME",
            "<fill me in>",
            "replace-me",
            "",
        ):
            self.assertTrue(gitops.unresolved(value), value)

    def test_resolved_values_pass(self):
        for value in ("123456789012", "vpc-0abc", "us-east-1", "0.1.0"):
            self.assertFalse(gitops.unresolved(value), value)

    def test_nested_placeholders_are_detected(self):
        self.assertTrue(gitops.unresolved({"a": {"b": ["ok", "REPLACE_ME"]}}))
        self.assertFalse(gitops.unresolved({"a": {"b": ["ok", "fine"]}}))


class ValidationTest(unittest.TestCase):
    """validate() reads from disk, so these check the rules it enforces."""

    def test_only_configured_environments_validate(self):
        # An environment holds placeholders until `make configure-gitops-values`
        # fills it. validate() must reject it until then.
        for name in gitops.registered_envs():
            with self.subTest(name):
                if gitops.unresolved(gitops.env_config(name)):
                    with self.assertRaises(SystemExit):
                        gitops.validate(name)
                else:
                    gitops.validate(name)

    def test_production_does_not_enable_automated_prune(self):
        prune = gitops.env_config("production")["syncPolicy"]["automated"].get("prune", False)
        self.assertFalse(prune)

    def test_production_does_not_track_main(self):
        self.assertNotEqual(gitops.env_config("production")["targetRevision"], "main")

    def test_no_environment_references_another_environment(self):
        others = set(gitops.registered_envs())
        for name in gitops.registered_envs():
            env = gitops.env_config(name)
            for path in ("aws.clusterName", "exampleApp.secretManagerPath", "exampleApp.valuesFile"):
                value = gitops.nested_get(env, path)
                for other in others - {name}:
                    self.assertNotIn(other, value, f"{name}: {path}={value}")

    def test_project_name_may_contain_an_environment_name(self):
        env = env_fixture("production")
        env["aws"]["clusterName"] = "devops-platform-production"
        env["exampleApp"]["secretManagerPath"] = "devops-platform/production/example-app"
        self.assertEqual(gitops.references_env(env, "dev"), [])

    def test_references_to_another_environment_are_found(self):
        self.assertEqual(
            gitops.references_env(env_fixture("dev"), "dev"),
            ["aws.clusterName", "exampleApp.secretManagerPath", "exampleApp.valuesFile"],
        )

    def test_image_tag_is_never_latest(self):
        for name in gitops.registered_envs():
            self.assertNotEqual(gitops.env_config(name)["exampleApp"]["image"]["tag"], "latest")

    def test_duplicate_application_names_are_impossible(self):
        for name in gitops.registered_envs():
            env = gitops.env_config(name)
            enabled = [c for c in gitops.components() if gitops.nested_get(env, c["enabledKey"])]
            names = [gitops.app_name(env, c) for c in enabled]
            self.assertEqual(len(names), len(set(names)), names)

    def test_component_source_paths_exist(self):
        env = env_fixture()
        for item in gitops.components():
            source = item["source"]
            if "path" in source:
                self.assertTrue((gitops.ROOT / gitops.repo_path(env, source["path"])).exists(), item["name"])

    def test_env_helm_values_files_exist(self):
        for name in gitops.registered_envs():
            env = gitops.env_config(name)
            values = gitops.ROOT / "gitops/apps/example-app/chart" / env["exampleApp"]["valuesFile"]
            self.assertTrue(values.is_file(), str(values))

    def test_invalid_value_path_raises(self):
        with self.assertRaises(KeyError):
            gitops.nested_get(env_fixture(), "aws.roles.doesNotExist")


class YamlTest(unittest.TestCase):
    def test_scalars_are_quoted_so_yaml_never_reinterprets_them(self):
        self.assertEqual(gitops.yaml_scalar("0.1.0"), '"0.1.0"')
        self.assertEqual(gitops.yaml_scalar(True), "true")
        self.assertEqual(gitops.yaml_scalar(20), "20")

    def test_rendering_is_deterministic(self):
        env = env_fixture()
        manifest = gitops.app_manifest(env, component("example-app"))
        self.assertEqual(gitops.to_yaml(manifest), gitops.to_yaml(json.loads(json.dumps(manifest))))


if __name__ == "__main__":
    unittest.main()
