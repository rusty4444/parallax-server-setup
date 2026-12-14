"""Unit tests that run without Synapse, ffmpeg or Docker.

A small stand-in for the parts of ``synapse.module_api`` that the module
imports is installed before the module is loaded.
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest


class ConfigError(Exception):
    pass


class _UserID:
    @staticmethod
    def from_string(value: str) -> str:
        return value


def _install_stub() -> None:
    synapse = types.ModuleType("synapse")
    module_api = types.ModuleType("synapse.module_api")
    errors = types.ModuleType("synapse.module_api.errors")
    module_api.EventBase = object
    module_api.ModuleApi = object
    module_api.UserID = _UserID
    errors.ConfigError = ConfigError
    module_api.errors = errors
    synapse.module_api = module_api
    sys.modules.setdefault("synapse", synapse)
    sys.modules.setdefault("synapse.module_api", module_api)
    sys.modules.setdefault("synapse.module_api.errors", errors)


_install_stub()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_video_thumbnails as bvt  # noqa: E402

parse = bvt.BridgeVideoThumbnails.parse_config


def test_defaults_and_valid_values_pass() -> None:
    assert parse(None) == {}
    cfg = {
        "max_edge": 800,
        "timeout_seconds": 15,
        "concurrency": 2,
        "max_video_bytes": 2147483648,
        "only_appservice_users": False,
        "ffmpeg": "ffmpeg",
    }
    assert parse(cfg) == cfg
    assert parse({"timeout_seconds": 2.5})["timeout_seconds"] == 2.5


@pytest.mark.parametrize(
    "cfg",
    [
        {"concurrency": 0},
        {"concurrency": -1},
        {"concurrency": "2"},
        {"concurrency": True},
        {"max_edge": 0},
        {"max_video_bytes": 0},
        {"timeout_seconds": 0},
        {"timeout_seconds": -5},
        {"timeout_seconds": "15"},
        {"ffmpeg": ""},
        {"ffmpeg": 3},
        ["not", "a", "mapping"],
    ],
)
def test_bad_values_are_rejected_at_startup(cfg) -> None:
    with pytest.raises(ConfigError):
        parse(cfg)


class _Event:
    type = "m.room.message"
    event_id = "$e"
    sender = "@ghost:local.test"

    def __init__(self, content: dict) -> None:
        self.content = content

    def is_state(self) -> bool:
        return False

    def get_dict(self) -> dict:
        return {"type": self.type, "sender": self.sender, "content": self.content}


def _module(seen: list) -> bvt.BridgeVideoThumbnails:
    m = bvt.BridgeVideoThumbnails.__new__(bvt.BridgeVideoThumbnails)
    m._server_name = "local.test"
    m._only_appservice = False
    m._api = types.SimpleNamespace(is_mine=lambda user: user.endswith(":local.test"))

    async def thumbnail(media_id, sender):
        seen.append(media_id)
        return "mxc://local.test/thumb", {"w": 8, "h": 8, "mimetype": "image/jpeg", "size": 1}

    m._thumbnail = thumbnail
    return m


def test_edit_with_local_media_is_handled_when_original_is_remote() -> None:
    seen: list = []
    content = {
        "msgtype": "m.video",
        "body": "* clip",
        "url": "mxc://remote.example/abc",
        "m.new_content": {"msgtype": "m.video", "body": "clip", "url": "mxc://local.test/vid1"},
    }
    result = asyncio.run(_module(seen)._replacement(_Event(content)))
    assert seen == ["vid1"]
    assert result is not None
    new = result["content"]["m.new_content"]
    assert new["info"]["thumbnail_url"] == "mxc://local.test/thumb"
    assert "info" not in result["content"]


def test_plain_local_video_still_gets_thumbnail() -> None:
    seen: list = []
    content = {"msgtype": "m.video", "body": "clip", "url": "mxc://local.test/vid2"}
    result = asyncio.run(_module(seen)._replacement(_Event(content)))
    assert seen == ["vid2"]
    assert result["content"]["info"]["thumbnail_url"] == "mxc://local.test/thumb"


def test_remote_only_video_is_left_alone() -> None:
    seen: list = []
    content = {"msgtype": "m.video", "body": "clip", "url": "mxc://remote.example/abc"}
    assert asyncio.run(_module(seen)._replacement(_Event(content))) is None
    assert seen == []


def test_jpeg_size_reads_sof() -> None:
    sof = b"\xff\xc0\x00\x11\x08\x00\x20\x00\x40" + b"\x00" * 10
    assert bvt._jpeg_size(b"\xff\xd8" + sof) == (64, 32)
    assert bvt._jpeg_size(b"not a jpeg") is None
