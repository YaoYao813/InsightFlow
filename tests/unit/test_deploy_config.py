"""Deployment configuration invariants that are easy to regress."""

from __future__ import annotations

import json

import yaml

from app.core.config import PROJECT_ROOT

PROD_COMPOSE = PROJECT_ROOT / "deploy" / "docker-compose.prod.yml"
OBS_COMPOSE = PROJECT_ROOT / "deploy" / "docker-compose.observability.yml"
PROM_CONFIG = PROJECT_ROOT / "deploy" / "observability" / "prometheus" / "prometheus.yml"
ALERTS = PROJECT_ROOT / "deploy" / "observability" / "prometheus" / "alerts.yml"
BLACKBOX = PROJECT_ROOT / "deploy" / "observability" / "blackbox" / "blackbox.yml"
DASHBOARD = (
    PROJECT_ROOT
    / "deploy"
    / "observability"
    / "grafana"
    / "dashboards"
    / "insightflow-overview.json"
)
DEPLOY_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "deploy.yml"
CI_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
DEPLOY_IMAGE = PROJECT_ROOT / "deploy" / "deploy-image.sh"
DEPLOY = PROJECT_ROOT / "deploy" / "deploy.sh"


def test_init_syncs_semantics_before_bootstrap_admin() -> None:
    """The catalogue must exist before bootstrap_admin seeds mask policies."""
    compose = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    command = compose["services"]["init"]["command"]

    assert command.index("app.semantic.loader") < command.index("app.db.bootstrap_admin")
    assert command.index("app.db.bootstrap_admin") < command.index("app.db.security_check")


def test_observability_configs_parse_and_cover_expected_targets() -> None:
    compose = yaml.safe_load(OBS_COMPOSE.read_text(encoding="utf-8"))
    services = compose["services"]
    assert {
        "prometheus",
        "grafana",
        "node-exporter",
        "blackbox-exporter",
        "alertmanager",
    } <= set(services)
    assert services["prometheus"]["ports"] == ["127.0.0.1:9090:9090"]
    assert services["grafana"]["ports"] == ["127.0.0.1:3000:3000"]
    assert services["alertmanager"]["ports"] == ["127.0.0.1:9093:9093"]

    prometheus = yaml.safe_load(PROM_CONFIG.read_text(encoding="utf-8"))
    jobs = {job["job_name"]: job for job in prometheus["scrape_configs"]}
    assert jobs["insightflow-api"]["metrics_path"] == "/internal/metrics"
    assert jobs["insightflow-api"]["static_configs"][0]["targets"] == ["api:8000"]
    assert "insightflow-ready" in jobs
    assert "alertmanager" in jobs
    assert prometheus["alerting"]["alertmanagers"][0]["static_configs"][0]["targets"] == [
        "alertmanager:9093"
    ]

    blackbox = yaml.safe_load(BLACKBOX.read_text(encoding="utf-8"))
    assert "http_2xx" in blackbox["modules"]

    alerts = yaml.safe_load(ALERTS.read_text(encoding="utf-8"))
    names = {
        rule["alert"] for group in alerts["groups"] for rule in group["rules"] if "alert" in rule
    }
    assert {
        "InsightFlowApiDown",
        "InsightFlowReadyFailing",
        "InsightFlowHigh5xxRate",
        "InsightFlowP95LatencyHigh",
        "InsightFlowAgentErrorRateHigh",
        "InsightFlowLlmErrors",
        "InsightFlowGuardRejectionSpike",
        "InsightFlowDailyTokenBudget",
        "InsightFlowDiskUsageHigh",
    } <= names

    expressions = "\n".join(
        rule["expr"] for group in alerts["groups"] for rule in group["rules"] if "expr" in rule
    )
    for metric in (
        "insightflow_http_requests_total",
        "insightflow_agent_runs_total",
        "insightflow_llm_errors_total",
        "insightflow_guard_rejections_total",
        "insightflow_agent_tokens_total",
        "node_filesystem_size_bytes",
        "probe_success",
        "up",
    ):
        assert metric in expressions, metric


def test_grafana_dashboard_is_valid_and_uses_provisioned_datasource() -> None:
    dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    assert dashboard["uid"] == "insightflow-overview"
    assert len(dashboard["panels"]) >= 10
    panel_ids = [panel["id"] for panel in dashboard["panels"]]
    assert len(panel_ids) == len(set(panel_ids))
    for panel in dashboard["panels"]:
        assert panel["datasource"]["uid"] == "prometheus"
        assert panel["targets"], panel["title"]


def test_deploy_workflow_is_manual_and_protected() -> None:
    workflow = yaml.safe_load(DEPLOY_WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow.get("on") or workflow.get(True)
    assert "workflow_dispatch" in triggers
    assert "push" not in triggers

    job = workflow["jobs"]["deploy"]
    assert job["environment"] == "production"
    assert workflow["permissions"]["packages"] == "read"
    assert workflow["concurrency"]["group"] == "insightflow-production"

    step_text = json.dumps(job["steps"], ensure_ascii=False)
    assert "deploy-image.sh" in step_text
    assert "deploy" in str(triggers["workflow_dispatch"]["inputs"]["confirm"]).lower()


def test_deploy_image_script_backs_up_and_rolls_back() -> None:
    script = DEPLOY_IMAGE.read_text(encoding="utf-8")
    assert "./backup.sh" in script
    assert "docker compose" in script and "pull api" in script
    assert "--profile init run --rm init" in script
    assert "rollback" in script
    assert "8000/ready" in script
    assert "docker-compose.observability.yml" in script


def test_deploy_scripts_can_include_observability_overlay() -> None:
    for path in (DEPLOY, DEPLOY_IMAGE):
        script = path.read_text(encoding="utf-8")
        assert "OBSERVABILITY" in script, path
        assert "docker-compose.observability.yml" in script, path


def test_ci_validates_observability_configs() -> None:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    assert "observability" in workflow["jobs"]
    step_text = json.dumps(workflow["jobs"]["observability"]["steps"], ensure_ascii=False)
    assert "promtool" in step_text
    assert "insightflow-overview.json" in step_text
