from datetime import UTC, datetime
from types import SimpleNamespace as NS

import pytest

from app import k8s_tools


def _container_status(name="app", ready=True, restarts=0, waiting=None, last_terminated=None):
    return NS(
        name=name,
        image="repo/app:1",
        ready=ready,
        restart_count=restarts,
        state=NS(waiting=waiting, terminated=None),
        last_state=NS(terminated=last_terminated),
    )


def _pod(name, phase="Running", statuses=None):
    return NS(
        metadata=NS(name=name),
        spec=NS(node_name="node-1", containers=[NS(name="app", resources=None)]),
        status=NS(phase=phase, container_statuses=statuses or [], conditions=[]),
    )


class FakeCore:
    def __init__(self):
        self.log_calls = []

    def list_namespaced_pod(self, namespace):
        return NS(
            items=[
                _pod("web-1", statuses=[_container_status(restarts=2)]),
                _pod("web-2", statuses=[_container_status(ready=False)]),
            ]
        )

    def read_namespaced_pod(self, name, namespace):
        return _pod(
            name,
            statuses=[
                _container_status(
                    ready=False,
                    restarts=5,
                    waiting=NS(reason="CrashLoopBackOff", message="back-off restarting"),
                    last_terminated=NS(reason="OOMKilled", exit_code=137),
                )
            ],
        )

    def read_namespaced_pod_log(self, name, namespace, **kwargs):
        self.log_calls.append(kwargs)
        return "connecting with password=hunter2\nAuthorization: Bearer abc.def.ghi\nkey AKIAABCDEFGHIJKLMNOP\n"

    def list_namespaced_event(self, namespace, field_selector):
        assert field_selector == "type=Warning"
        old = datetime(2026, 1, 1, tzinfo=UTC)
        new = datetime(2026, 1, 2, tzinfo=UTC)

        def ev(reason, ts):
            return NS(
                last_timestamp=ts,
                event_time=None,
                metadata=NS(creation_timestamp=ts),
                involved_object=NS(kind="Pod", name="web-1"),
                reason=reason,
                message=f"{reason} happened",
                count=1,
            )

        return NS(items=[ev("Old", old), ev("BackOff", new)])


@pytest.fixture
def fake_core(monkeypatch):
    core = FakeCore()
    monkeypatch.setattr(k8s_tools, "_core", lambda: core)
    return core


def test_disallowed_namespace_is_refused(fake_core):
    result = k8s_tools.list_pods("kube-system")
    assert "error" in result
    assert "not allowed" in result["error"]


def test_list_pods_summarises_status(fake_core):
    result = k8s_tools.list_pods("default")
    assert result["pods"][0] == {"name": "web-1", "phase": "Running", "ready": "1/1", "restarts": 2, "node": "node-1"}
    assert result["pods"][1]["ready"] == "0/1"


def test_describe_pod_shows_crash_reasons(fake_core):
    container = k8s_tools.describe_pod("web-1", "default")["containers"][0]
    assert container["waiting"]["reason"] == "CrashLoopBackOff"
    assert container["last_terminated"] == {"reason": "OOMKilled", "exit_code": 137}


def test_logs_are_redacted_and_clamped(fake_core):
    result = k8s_tools.get_pod_logs("web-1", "default", tail_lines=10_000)
    assert fake_core.log_calls[0]["tail_lines"] == 100  # clamped to MAX_LOG_LINES
    assert "hunter2" not in result["logs"]
    assert "abc.def.ghi" not in result["logs"]
    assert "AKIAABCDEFGHIJKLMNOP" not in result["logs"]
    assert "[REDACTED]" in result["logs"]


def test_events_newest_first(fake_core):
    events = k8s_tools.get_warning_events("default")["events"]
    assert [e["reason"] for e in events] == ["BackOff", "Old"]


def test_redact_leaves_normal_text_alone():
    assert k8s_tools.redact("GET /healthz 200 OK") == "GET /healthz 200 OK"
