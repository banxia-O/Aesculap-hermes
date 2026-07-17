"""Daemon -> notifier integration (PRD §8.3, §11).

A confirmed fault routed to human must produce an actionable, key-safe
notification through the configured channel.
"""

import subprocess

from aesculap.audit.log import AuditLog
from aesculap.config import (
    Config,
    DetectorsConfig,
    NotifyConfig,
    ProbeConfig,
    ScopeConfig,
    TriageConfig,
)
from aesculap.daemon import Daemon
from aesculap.events import DetectionEvent, EventSource
from aesculap.gate.blast_radius import BlastRadiusGate
from aesculap.gate.scope import ScopeGate
from aesculap.gate.tripwires import TripwireGate
from aesculap.llm.base import LLMProvider, LLMResponse
from aesculap.pipeline import Pipeline
from aesculap.triage.triager import Triager


class FakeProvider(LLMProvider):
    def __init__(self, reply):
        super().__init__(model="fake")
        self._reply = reply

    def complete(self, system, user, *, max_tokens=1024):
        return LLMResponse(text=self._reply, model=self.model)


def make_daemon(tmp_path, sent_box, language="en"):
    cfg = Config(
        scope=ScopeConfig(tier="A", project_root=str(tmp_path / "proj")),
        state_dir=str(tmp_path / "state"),
        audit_log_path=str(tmp_path / "audit.jsonl"),
        mode="fix",
        probes=[],
        detectors=DetectorsConfig(log_paths=[]),
        triage=TriageConfig(provider="anthropic", model="m"),
        notify=NotifyConfig(
            command_template="send {message}", language=language
        ),
    )
    audit = AuditLog(cfg.audit_log_path)
    daemon = Daemon(cfg, audit)
    # Replace the notifier's runner so nothing actually shells out.
    def runner(command):
        sent_box.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")
    daemon.notifier._runner = runner
    return daemon, audit


def human_triage_json(diagnosis="key expired"):
    # 401 -> missing key -> human, with a secret in the evidence to scrub
    return ('{"diagnosis":"' + diagnosis + '","blast_radius":"infra",'
            '"reversible":false,"route":"human",'
            '"needs_human_reason":"missing_key","actions":[]}')


def test_daemon_wires_config_language_into_triager(tmp_path):
    daemon, _ = make_daemon(tmp_path, [], language="zh-CN")

    assert daemon.pipeline is not None
    assert "diagnosis" in daemon.pipeline.triager.system_prompt
    assert "MUST use Simplified Chinese" in daemon.pipeline.triager.system_prompt


def test_human_escalation_sends_notification(tmp_path):
    sent = []
    daemon, audit = make_daemon(tmp_path, sent)
    # Patch the triager to our fake reply.
    daemon.pipeline.triager = Triager(FakeProvider(human_triage_json()))
    event = DetectionEvent(
        source=EventSource.LOG_WATCHER, fingerprint="log:x",
        summary="auth failure", evidence="401 unauthorized sk-secret12345678",
        related_probes=["api"],
    )
    daemon._pipeline_confirmed(event)
    assert len(sent) == 1
    # key-safety: the secret must not appear in the sent message
    assert "sk-secret12345678" not in sent[0]
    events = [r["event"] for r in audit.read_all()]
    assert "notify_human" in events


def test_human_escalation_uses_configured_language(tmp_path):
    sent = []
    daemon, _ = make_daemon(tmp_path, sent, language="zh-CN")
    daemon.pipeline.triager = Triager(
        FakeProvider(human_triage_json("密钥已过期")),
        notification_language="zh-CN",
    )
    event = DetectionEvent(
        source=EventSource.LOG_WATCHER, fingerprint="log:zh",
        summary="认证失败", evidence="401 unauthorized",
        related_probes=["api"],
    )

    daemon._pipeline_confirmed(event)

    assert len(sent) == 1
    assert "蛇杖需要你看一眼" in sent[0]
    assert "你需要做什么" in sent[0]
    assert "自动修复链路未能安全完成，已转交人工" in sent[0]
    assert "route human accepted" not in sent[0]


def test_degraded_triage_is_localized_for_human(tmp_path):
    sent = []
    daemon, _ = make_daemon(tmp_path, sent, language="zh-CN")
    daemon.pipeline.triager = Triager(
        FakeProvider("not valid json"), notification_language="zh-CN"
    )
    event = DetectionEvent(
        source=EventSource.LOG_WATCHER, fingerprint="log:degraded-zh",
        summary="分诊失败", evidence="invalid response",
        related_probes=["api"],
    )

    daemon._pipeline_confirmed(event)

    assert len(sent) == 1
    assert "自动分诊失败，已安全降级为人工处理" in sent[0]
    assert "triage degraded to human" not in sent[0]


def test_observe_mode_does_not_notify(tmp_path):
    sent = []
    daemon, audit = make_daemon(tmp_path, sent)
    daemon.remediation.mode = "observe"
    daemon.pipeline.triager = Triager(FakeProvider(human_triage_json()))
    event = DetectionEvent(source=EventSource.LOG_WATCHER, fingerprint="log:y",
                           summary="auth failure")
    daemon._pipeline_confirmed(event)
    assert sent == []  # observe never acts/notifies via remediation
