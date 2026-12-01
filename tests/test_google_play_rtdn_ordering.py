import pytest

from dang.billing.google_play_rtdn import (
    GooglePlayRtdnReceiver,
    RtdnPayloadError,
    parse_rtdn_publish_time,
)


def _rtdn_envelope(publish_time):
    import base64
    import json

    data = {
        "packageName": "com.example.dingdang",
        "subscriptionNotification": {
            "notificationType": 2,
            "purchaseToken": "opaque-token",
            "subscriptionId": "dingdang_monthly",
        },
    }
    message = {
        "messageId": "message-ordering-test",
        "data": base64.b64encode(json.dumps(data).encode()).decode(),
    }
    if publish_time is not None:
        message["publishTime"] = publish_time
    return {"message": message}


@pytest.mark.parametrize("publish_time", [None, "", "2026-11-27T10:00:00", "not-a-time"])
def test_rtdn_rejects_missing_or_timezone_ambiguous_publish_time(publish_time):
    with pytest.raises(RtdnPayloadError):
        GooglePlayRtdnReceiver.decode(_rtdn_envelope(publish_time))


def test_rtdn_publish_time_is_normalized_to_utc():
    parsed = parse_rtdn_publish_time("2026-11-27T11:00:00+01:00")
    assert parsed.isoformat() == "2026-11-27T10:00:00+00:00"
