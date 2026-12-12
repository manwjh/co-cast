# -*- coding: utf-8 -*-
"""纯 /rtc v6 wire 辅助函数；不依赖应用配置、日志或网络。"""

from __future__ import annotations

import json
import uuid

from .protocol import (
    CODEC_OPUS,
    EV_CANCEL,
    EV_SESSION_CONFIG_PATCH,
    EV_SESSION_CONFIGURE,
    EV_SESSION_INJECT,
    EV_SESSION_INTERRUPT,
    MODES,
)

COMMAND_EVENTS = frozenset({
    EV_SESSION_CONFIGURE, EV_SESSION_CONFIG_PATCH, EV_CANCEL,
    EV_SESSION_INJECT, EV_SESSION_INTERRUPT,
})


def parse_created(message: dict) -> tuple[int, dict, set[str]]:
    try:
        version = int(message.get("protocol_version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version != 6:
        raise ValueError("RTC 需要 protocol v6，收到 v%s" % version)
    capabilities = dict(message.get("capabilities") or {})
    if not capabilities:
        raise ValueError("session.created 缺少 capabilities")
    assist = capabilities.get("assist") or {}
    clock = capabilities.get("clock") or {}
    features = {
        name for name, enabled in (
            ("assist", assist.get("enabled")),
            ("assist.pull", assist.get("pull")),
            ("clock", clock.get("enabled")),
            ("hold", clock.get("hold")),
            ("barge.always", clock.get("barge_always")),
        ) if enabled
    }
    return version, capabilities, features


def connection_state(message: dict, conversation_id: str = "") -> dict:
    version, capabilities, features = parse_created(message)
    # capabilities.modes 是 0.9.0 起才有的：缺席 = 老 v6 网关，只认 conversation。
    advertised = capabilities.get("modes")
    modes = tuple(str(m) for m in advertised) if isinstance(advertised, list) else ()
    try:
        history_turns = int(message.get("history_turns") or 0)
    except (TypeError, ValueError):
        history_turns = 0
    return {
        "session_id": message.get("session_id") or message.get("id") or "",
        "session_request_id": message.get("session_request_id") or "",
        "protocol_version": version,
        "capabilities": capabilities,
        "features": features,
        "modes": modes,
        "rejected_features": dict(message.get("rejected_features") or {}),
        "limits": dict(message.get("limits") or {}),
        "conversation_id": str(message.get("conversation_id") or conversation_id),
        "resumed": bool(message.get("resumed")),
        "history_turns": history_turns,
        "configure_required": bool(message.get("configure_required")),
        "last_seq": int(message.get("seq") or 0),
        "configured": False,
        "config_applied": {},
        "unsupported": [],
        "invalid_fields": [],
        "configure_payload": {},
        "command_ids": {},
        "audio_active": False,
        "current_turn_id": "",
        "dropped_audio_frames": 0,
        "finish_code": "",
        "clock_bound": False,
    }


def audio_format(created: dict, direction: str) -> dict:
    try:
        return dict(created["capabilities"]["audio"][direction])
    except (KeyError, TypeError) as exc:
        raise ValueError("session.created 缺 capabilities.audio.%s" % direction) from exc


def make_capabilities(codec: str, output_codec: str, features: list[str],
                      modes: tuple[str, ...] = MODES) -> dict:
    return {
        "assist": {"enabled": "assist" in features, "pull": "assist.pull" in features},
        "clock": {
            "enabled": "clock" in features,
            "hold": "hold" in features,
            "barge_always": "barge.always" in features,
        },
        "control": {"client_event_id": True},
        "errors": {"version": 2},
        "modes": list(modes),
        "audio": {
            "uplink": {
                "codec": codec,
                "sample_rate": 48000 if codec == CODEC_OPUS else 16000,
                "channels": 1,
                "frame_ms": 20,
            },
            "downlink": {
                "codec": output_codec,
                "sample_rate": 48000 if output_codec == CODEC_OPUS else 24000,
                "channels": 1,
                "frame_ms": 20 if output_codec == CODEC_OPUS else 60,
            },
        },
    }


def config_receipt(message: dict, fields: set[str]) -> dict:
    return {
        "unsupported": [
            key for key in message
            if key not in fields and key not in ("event", "client_event_id")
        ],
        "invalid_fields": [],
        "client_event_id": message.get("client_event_id"),
    }


def new_command_id(event: str, supplied=None) -> str:
    return str(supplied or "").strip() or "%s-%s" % (event, uuid.uuid4().hex[:12])


def note_command_id(command_ids: dict, data: str) -> None:
    try:
        payload = json.loads(data)
    except Exception:
        return
    if not isinstance(payload, dict):
        return
    event = payload.get("event")
    command_id = payload.get("client_event_id")
    if event and command_id:
        command_ids[event] = command_id


def rebind_command_id(data: str, command_ids: dict) -> str:
    try:
        payload = json.loads(data)
    except Exception:
        return data
    if not isinstance(payload, dict):
        return data
    source = {
        "session.ready": EV_SESSION_CONFIGURE,
        "session.config.patched": EV_SESSION_CONFIG_PATCH,
        "cancel.ack": EV_CANCEL,
        "response.canceled": EV_CANCEL,
        "session.injected": EV_SESSION_INJECT,
    }.get(payload.get("event"))
    if not source:
        return data
    command_id = command_ids.get(source)
    if command_id:
        payload["client_event_id"] = command_id
    else:
        payload.pop("client_event_id", None)
    return json.dumps(payload, ensure_ascii=False)
