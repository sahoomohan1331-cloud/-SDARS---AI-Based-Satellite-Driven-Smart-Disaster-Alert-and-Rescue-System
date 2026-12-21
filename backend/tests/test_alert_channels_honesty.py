from services.advanced_alert_system import (
    Alert,
    AlertChannel,
    AlertSeverity,
    AdvancedAlertSystem,
)
from services.alert_manager import AlertManager


def test_alert_manager_reports_sms_unimplemented_without_mock_print(capsys):
    mgr = AlertManager()
    alerts = mgr.process_prediction(
        {
            "location_name": "Bhubaneswar",
            "overall_risk_level": "HIGH",
            "primary_threat": "cyclone",
            "cyclone": {"confidence": 0.85},
        }
    )
    out = capsys.readouterr().out
    assert "MOCK SMS SENT" not in out

    sms_alerts = [a for a in alerts if a.get("type") == "SMS/PUSH"]
    assert len(sms_alerts) == 1
    assert sms_alerts[0]["channel"] == "sms"
    assert sms_alerts[0]["status"] == "unimplemented"


def test_advanced_alert_system_sms_and_push_return_unimplemented(capsys):
    system = AdvancedAlertSystem()
    alert = Alert(
        alert_id="TEST-001",
        severity=AlertSeverity.CRITICAL,
        disaster_type="flood",
        location={"name": "Cuttack", "lat": 20.46, "lon": 85.88},
        title="Flood warning",
        message="River level rising",
        channels=[AlertChannel.SMS, AlertChannel.PUSH],
        metadata={"confidence": 0.9},
    )
    results = system._send_notifications(alert)
    out = capsys.readouterr().out
    assert "MOCK" not in out
    assert results == [
        {
            "channel": "sms",
            "status": "unimplemented",
            "reason": "SMS provider not configured",
        },
        {
            "channel": "push",
            "status": "unimplemented",
            "reason": "Push provider not configured",
        },
    ]
