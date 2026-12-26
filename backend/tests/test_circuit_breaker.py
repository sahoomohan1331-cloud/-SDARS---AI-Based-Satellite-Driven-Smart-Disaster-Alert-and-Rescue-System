import requests

from services import circuit_breaker, spei_service
from services.circuit_breaker import CircuitBreakerRegistry, breakers


def test_circuit_breaker_opens_and_recovers(monkeypatch):
    clock = {"now": 100.0}
    monkeypatch.setattr(circuit_breaker.time, "monotonic", lambda: clock["now"])

    reg = CircuitBreakerRegistry(failure_threshold=2, cooldown_seconds=0.05)
    assert reg.is_open("svc") is False
    assert reg.record_failure("svc") is False
    assert reg.is_open("svc") is False
    assert reg.record_failure("svc") is True
    assert reg.is_open("svc") is True

    # Still within cooldown window
    clock["now"] = 100.04
    assert reg.is_open("svc") is True

    # Past cooldown window — breaker recovers cleanly
    clock["now"] = 100.06
    assert reg.is_open("svc") is False

    reg.record_failure("svc")
    reg.record_success("svc")
    assert reg.record_failure("svc") is False
    assert reg.is_open("svc") is False


def test_spei_negative_cache_skips_repeat_upstream_timeouts(monkeypatch):
    spei_service._SPEI_CACHE.clear()
    breakers.reset("open_meteo_archive")
    calls = {"n": 0}

    def failing_get(*args, **kwargs):
        calls["n"] += 1
        raise requests.exceptions.ReadTimeout("simulated timeout")

    monkeypatch.setattr(spei_service.requests, "get", failing_get)
    try:
        r1 = spei_service.get_spei_summary_for_location(12.34, 56.78, timeout=1.0)
        r2 = spei_service.get_spei_summary_for_location(12.34, 56.78, timeout=1.0)
        assert r1 is None
        assert r2 is None
        assert calls["n"] == 1
    finally:
        spei_service._SPEI_CACHE.clear()
        breakers.reset("open_meteo_archive")
