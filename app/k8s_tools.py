"""Read-only Kubernetes tools the agent can call.

Every function here is handed to Gemini as a tool. Gemini reads the type hints
and docstrings to decide when and how to call them, so keep both accurate.

Safety rules:
- Read-only: there is no tool that creates, edits or deletes anything.
- Namespaces are limited to ALLOWED_NAMESPACES (and RBAC enforces the same thing).
- Logs are size-limited and common secret patterns are redacted before they are
  sent to the LLM.
"""

import re
from functools import lru_cache
from typing import Any

from kubernetes import client, config
from kubernetes.client.rest import ApiException

from app.config import get_settings

_REDACTIONS = [
    # Bearer tokens first, so "Authorization: Bearer <token>" loses the token itself.
    (re.compile(r"(?i)\bbearer\s+[a-z0-9._\-~+/=]+"), "Bearer [REDACTED]"),
    # key=value / key: value pairs that look like credentials
    (
        re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key)\b(\s*[:=]\s*)(\S+)"),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "[REDACTED_GOOGLE_KEY]"),
]


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


@lru_cache
def _load_config() -> None:
    try:
        config.load_incluster_config()  # running inside the cluster
    except config.ConfigException:
        config.load_kube_config()  # local development with ~/.kube/config


def _core() -> client.CoreV1Api:
    _load_config()
    return client.CoreV1Api()


def _apps() -> client.AppsV1Api:
    _load_config()
    return client.AppsV1Api()


def _namespace_error(namespace: str) -> dict[str, Any] | None:
    allowed = get_settings().allowed_namespaces
    if namespace not in allowed:
        return {"error": f"Namespace '{namespace}' is not allowed. Allowed namespaces: {list(allowed)}"}
    return None


def _api_error(exc: ApiException) -> dict[str, Any]:
    return {"error": f"Kubernetes API error {exc.status}: {exc.reason}"}


def list_allowed_namespaces() -> dict[str, Any]:
    """Returns the namespaces this agent is allowed to inspect."""
    return {"namespaces": list(get_settings().allowed_namespaces)}


def list_pods(namespace: str) -> dict[str, Any]:
    """Lists pods in a namespace with their phase, readiness and restart counts.

    Args:
        namespace: The Kubernetes namespace to look in.
    """
    if err := _namespace_error(namespace):
        return err
    try:
        pods = _core().list_namespaced_pod(namespace).items
    except ApiException as exc:
        return _api_error(exc)

    result = []
    for pod in pods:
        statuses = pod.status.container_statuses or []
        result.append(
            {
                "name": pod.metadata.name,
                "phase": pod.status.phase,
                "ready": f"{sum(1 for s in statuses if s.ready)}/{len(statuses)}",
                "restarts": sum(s.restart_count for s in statuses),
                "node": pod.spec.node_name,
            }
        )
    return {"namespace": namespace, "pods": result}


def describe_pod(pod_name: str, namespace: str) -> dict[str, Any]:
    """Shows the detailed state of one pod: container states, waiting reasons
    (for example CrashLoopBackOff or ImagePullBackOff), the last termination
    reason (for example OOMKilled), exit codes, images and resource limits.

    Args:
        pod_name: Name of the pod.
        namespace: The Kubernetes namespace of the pod.
    """
    if err := _namespace_error(namespace):
        return err
    try:
        pod = _core().read_namespaced_pod(pod_name, namespace)
    except ApiException as exc:
        return _api_error(exc)

    resources = {c.name: c.resources.to_dict() if c.resources else {} for c in pod.spec.containers}
    containers = []
    for s in pod.status.container_statuses or []:
        info: dict[str, Any] = {
            "name": s.name,
            "image": s.image,
            "ready": s.ready,
            "restarts": s.restart_count,
            "resources": resources.get(s.name, {}),
        }
        if s.state and s.state.waiting:
            info["waiting"] = {"reason": s.state.waiting.reason, "message": s.state.waiting.message}
        if s.state and s.state.terminated:
            info["terminated"] = {"reason": s.state.terminated.reason, "exit_code": s.state.terminated.exit_code}
        if s.last_state and s.last_state.terminated:
            info["last_terminated"] = {
                "reason": s.last_state.terminated.reason,
                "exit_code": s.last_state.terminated.exit_code,
            }
        containers.append(info)

    conditions = [{"type": c.type, "status": c.status, "reason": c.reason} for c in pod.status.conditions or []]
    return {
        "name": pod.metadata.name,
        "namespace": namespace,
        "phase": pod.status.phase,
        "node": pod.spec.node_name,
        "conditions": conditions,
        "containers": containers,
    }


def get_pod_logs(pod_name: str, namespace: str, tail_lines: int = 50, previous: bool = False) -> dict[str, Any]:
    """Gets the most recent log lines of a pod. Secrets in the logs are redacted.

    Args:
        pod_name: Name of the pod.
        namespace: The Kubernetes namespace of the pod.
        tail_lines: How many of the most recent lines to return.
        previous: Set to true to read logs of the previous (crashed) container,
            which is useful for pods in CrashLoopBackOff.
    """
    if err := _namespace_error(namespace):
        return err
    tail_lines = max(1, min(int(tail_lines), get_settings().max_log_lines))
    try:
        logs = _core().read_namespaced_pod_log(
            pod_name, namespace, tail_lines=tail_lines, previous=previous, timestamps=True
        )
    except ApiException as exc:
        return _api_error(exc)
    return {"pod": pod_name, "namespace": namespace, "lines": tail_lines, "logs": redact(logs or "")}


def get_warning_events(namespace: str, limit: int = 20) -> dict[str, Any]:
    """Lists the most recent Warning events in a namespace, such as failed
    scheduling, failed image pulls, failed probes and back-off restarts.

    Args:
        namespace: The Kubernetes namespace to look in.
        limit: Maximum number of events to return.
    """
    if err := _namespace_error(namespace):
        return err
    try:
        events = _core().list_namespaced_event(namespace, field_selector="type=Warning").items
    except ApiException as exc:
        return _api_error(exc)

    def _when(e: Any) -> str:
        ts = e.last_timestamp or e.event_time or e.metadata.creation_timestamp
        return ts.isoformat() if ts else ""

    events = sorted(events, key=_when, reverse=True)[: max(1, min(int(limit), 50))]
    return {
        "namespace": namespace,
        "events": [
            {
                "time": _when(e),
                "object": f"{e.involved_object.kind}/{e.involved_object.name}",
                "reason": e.reason,
                "message": redact(e.message or ""),
                "count": e.count,
            }
            for e in events
        ],
    }


def list_deployments(namespace: str) -> dict[str, Any]:
    """Lists deployments in a namespace with desired, ready and available replicas.

    Args:
        namespace: The Kubernetes namespace to look in.
    """
    if err := _namespace_error(namespace):
        return err
    try:
        deployments = _apps().list_namespaced_deployment(namespace).items
    except ApiException as exc:
        return _api_error(exc)
    return {
        "namespace": namespace,
        "deployments": [
            {
                "name": d.metadata.name,
                "desired": d.spec.replicas,
                "ready": d.status.ready_replicas or 0,
                "available": d.status.available_replicas or 0,
                "images": [c.image for c in d.spec.template.spec.containers],
            }
            for d in deployments
        ],
    }


TOOLS = [
    list_allowed_namespaces,
    list_pods,
    describe_pod,
    get_pod_logs,
    get_warning_events,
    list_deployments,
]
