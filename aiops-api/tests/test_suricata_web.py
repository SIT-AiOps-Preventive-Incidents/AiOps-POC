import asyncio
from unittest.mock import AsyncMock, Mock

from app import agent, detector, suricata


def test_main_alerts_accept_the_rule_and_report_the_wire_peer(monkeypatch):
    event = {"alert": {"signature_id": suricata.MAIN_LOGIN_BURST_SID}, "flow_id": (1 << 60) + 9,
             "src_ip": "192.0.2.10", "src_port": 8080, "dest_ip": "192.0.2.20", "dest_port": 49152, "ts": 123.4}
    query = AsyncMock(return_value=[event, {**event, "alert": {"signature_id": suricata.LOGIN_BURST_SID}},
                                    {**event, "dest_ip": "not an IP"}])
    monkeypatch.setattr(suricata, "events", query)

    assert asyncio.run(suricata.main_alerts()) == [
        {"ts": 123.4, "wire_peer": "192.0.2.20", "flow_id": str(event["flow_id"])}
    ]
    assert query.await_args.args[:2] == ("main", "alert")


def test_new_main_alert_becomes_an_incident_signal_once(monkeypatch):
    alert = {"ts": 123.4, "wire_peer": "192.0.2.20", "flow_id": "123"}
    monkeypatch.setattr(suricata, "main_alerts", AsyncMock(return_value=[alert]))
    detected = Mock(side_effect=[False, True])
    monkeypatch.setattr(detector.repo, "incident_detected_since", detected)

    signal, = asyncio.run(detector.check_main_sensor())
    assert (signal["kind"], signal["entity"], signal["suricata_alerts"]) == ("suricata_alert", "aiops-api", [alert])
    assert asyncio.run(detector.check_main_sensor()) == []
    detected.assert_called_with("suricata_alert", "aiops-api", 123.4)


def test_main_alert_analysis_uses_captured_evidence_and_manual_review():
    signal = {"kind": "suricata_alert", "entity": "aiops-api",
              "suricata_alerts": [{"ts": 123.4, "wire_peer": "192.0.2.20", "flow_id": "123"}]}
    run = Mock()
    facts, candidates = asyncio.run(agent.play_security(run, signal))
    assert candidates == [{"type": "manual", "params": {}}]
    result = asyncio.run(agent.summarize({"kind": signal["kind"]}, "security-auth-analysis", facts, candidates[0], run))
    assert result["model"] == "suricata-rule"
    assert "rejected or rate-limited" in result["root_cause"]
    assert "192.0.2.20 (flow 123)" in result["summary"]
