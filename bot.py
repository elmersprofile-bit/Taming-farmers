#!/usr/bin/env python3
"""Low-CPU Taming.io wild reindeer tracker and auto-taming helper.

The tracker captures a monitor region with mss, downscales it (0.5x by
default), and looks for the reindeer's red nose with a nearby brown-fur
check.  It then steers the player with W/A/S/D, waits to confirm that the
target is stationary, and sends the configured tame key or mouse click.

Run through run_bot.bat on Windows.  Press F8 at any time to stop.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import random
import sys
import threading
import time
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import mss
import numpy as np

LOG = logging.getLogger("reindeer_bot")

MOVE_TOKENS = ("up", "down", "left", "right")
TAME_TOKEN = "tame"


class ConfigError(ValueError):
    """Raised when config.json contains an invalid value."""


# ---------------------------------------------------------------------------
# Typed configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RegionConfig:
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class CaptureConfig:
    monitor: int
    region: RegionConfig
    scale: float
    fps_cap: float


@dataclass(frozen=True)
class HsvConfig:
    red_h_low_1: int
    red_h_high_1: int
    red_s_min: int
    red_v_min: int
    red_h_low_2: int
    red_h_high_2: int
    brown_h_low: int
    brown_h_high: int
    brown_s_min: int
    brown_v_min: int
    brown_v_max: int


@dataclass(frozen=True)
class DetectionConfig:
    hsv: HsvConfig
    roi_size_px: int
    lost_frames_before_full_scan: int
    min_contour_area: float
    max_contour_area: float
    min_aspect_ratio: float
    max_aspect_ratio: float
    min_fill_ratio: float
    min_red_solidity: float
    brown_pad_px: int
    min_brown_pixels: int
    min_brown_ratio: float
    min_fur_contact_ratio: float
    min_top_fur_ratio: float
    confirm_frames: int
    confirm_radius_px: float
    ignore_rects: tuple[tuple[int, int, int, int], ...]


@dataclass(frozen=True)
class TameBinding:
    kind: str
    key: str
    mouse_button: str
    click_x: Optional[int]
    click_y: Optional[int]


@dataclass(frozen=True)
class InputConfig:
    up: str
    down: str
    left: str
    right: str
    tame: TameBinding


@dataclass(frozen=True)
class PatrolConfig:
    interval_min_seconds: float
    interval_max_seconds: float
    tap_min_seconds: float
    tap_max_seconds: float
    diagonal_chance: float


@dataclass(frozen=True)
class ApproachConfig:
    tame_range_px: float
    axis_deadzone_px: float


@dataclass(frozen=True)
class VerifyConfig:
    min_seconds: float
    max_seconds: float
    stationary_radius_px: float


@dataclass(frozen=True)
class TameConfig:
    press_seconds: float
    wait_min_seconds: float
    wait_max_seconds: float


@dataclass(frozen=True)
class RecoverConfig:
    pause_seconds: float


@dataclass(frozen=True)
class OverlayConfig:
    enabled: bool
    show_roi: bool


@dataclass(frozen=True)
class Config:
    capture: CaptureConfig
    detection: DetectionConfig
    input: InputConfig
    patrol: PatrolConfig
    approach: ApproachConfig
    verify: VerifyConfig
    tame: TameConfig
    recover: RecoverConfig
    overlay: OverlayConfig
    start_delay_seconds: float


DEFAULT_CONFIG: dict[str, Any] = {
    "capture": {
        "monitor": 1,
        "region": {"left": 0, "top": 0, "width": 0, "height": 0},
        "scale": 0.5,
        "fps_cap": 18,
    },
    "detection": {
        "roi_size_px": 300,
        "lost_frames_before_full_scan": 8,
        "min_contour_area": 6,
        "max_contour_area": 260,
        "min_aspect_ratio": 0.65,
        "max_aspect_ratio": 1.55,
        "min_fill_ratio": 0.45,
        "min_red_solidity": 0.65,
        "brown_pad_px": 8,
        "min_brown_pixels": 16,
        "min_brown_ratio": 0.2,
        "min_fur_contact_ratio": 0.2,
        "min_top_fur_ratio": 0.12,
        "confirm_frames": 3,
        "confirm_radius_px": 12.0,
        "ignore_rects": [],
        "hsv": {
            "red_h_low_1": 0,
            "red_h_high_1": 10,
            "red_s_min": 160,
            "red_v_min": 140,
            "red_h_low_2": 170,
            "red_h_high_2": 180,
            "brown_h_low": 8,
            "brown_h_high": 22,
            "brown_s_min": 80,
            "brown_v_min": 50,
            "brown_v_max": 255,
        },
    },
    "input": {
        "keys": {"up": "w", "down": "s", "left": "a", "right": "d"},
        "tame": {
            "type": "key",
            "key": "e",
            "mouse_button": "left",
            "click_x": None,
            "click_y": None,
        },
    },
    "patrol": {
        "interval_min_seconds": 0.6,
        "interval_max_seconds": 1.25,
        "tap_min_seconds": 0.06,
        "tap_max_seconds": 0.13,
        "diagonal_chance": 0.25,
    },
    "approach": {
        "tame_range_px": 100.0,
        "axis_deadzone_px": 12.0,
    },
    "verify": {
        "min_seconds": 1.5,
        "max_seconds": 2.0,
        "stationary_radius_px": 20.0,
    },
    "tame": {
        "press_seconds": 0.08,
        "wait_min_seconds": 0.45,
        "wait_max_seconds": 0.75,
    },
    "recover": {"pause_seconds": 0.35},
    "overlay": {"enabled": True, "show_roi": False},
    "start_delay_seconds": 3.0,
}


# ---------------------------------------------------------------------------
# Configuration loading and validation
# ---------------------------------------------------------------------------

def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in base.items():
        result[key] = _deep_merge(value, {}) if isinstance(value, dict) else value
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _check_unknown(section: dict[str, Any], template: dict[str, Any], path: str) -> None:
    for key in section:
        if key.startswith("_"):
            continue
        if key not in template:
            full = f"{path}.{key}" if path else key
            raise ConfigError(f"Unknown option '{full}' in the config file.")


def _object(section: dict[str, Any], key: str, path: str) -> dict[str, Any]:
    label = f"{path}.{key}"
    value = section.get(key)
    if not isinstance(value, dict):
        raise ConfigError(f"Option '{label}' must be an object.")
    return value


def _number(
    section: dict[str, Any],
    key: str,
    path: str,
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
) -> float:
    label = f"{path}.{key}"
    value = section.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"Option '{label}' must be a number.")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigError(f"Option '{label}' must be a finite number.")
    if min_value is not None and number < min_value:
        raise ConfigError(f"Option '{label}' must be at least {min_value:g}.")
    if max_value is not None and number > max_value:
        raise ConfigError(f"Option '{label}' must be at most {max_value:g}.")
    return number


def _integer(
    section: dict[str, Any],
    key: str,
    path: str,
    min_value: Optional[int] = None,
    max_value: Optional[int] = None,
) -> int:
    label = f"{path}.{key}"
    value = section.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"Option '{label}' must be a whole number.")
    if min_value is not None and value < min_value:
        raise ConfigError(f"Option '{label}' must be at least {min_value}.")
    if max_value is not None and value > max_value:
        raise ConfigError(f"Option '{label}' must be at most {max_value}.")
    return value


def _string(section: dict[str, Any], key: str, path: str) -> str:
    label = f"{path}.{key}"
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"Option '{label}' must be a non-empty string.")
    return value.strip()


def _boolean(section: dict[str, Any], key: str, path: str) -> bool:
    label = f"{path}.{key}"
    value = section.get(key)
    if not isinstance(value, bool):
        raise ConfigError(f"Option '{label}' must be true or false.")
    return value


def _build_capture(sec: dict[str, Any]) -> CaptureConfig:
    template = DEFAULT_CONFIG["capture"]
    _check_unknown(sec, template, "capture")
    region_sec = _object(sec, "region", "capture")
    _check_unknown(region_sec, template["region"], "capture.region")
    left = _integer(region_sec, "left", "capture.region", 0, 100000)
    top = _integer(region_sec, "top", "capture.region", 0, 100000)
    width = _integer(region_sec, "width", "capture.region", 0, 100000)
    height = _integer(region_sec, "height", "capture.region", 0, 100000)
    if (width == 0) != (height == 0):
        raise ConfigError(
            "capture.region.width and capture.region.height must both be 0 "
            "(full monitor) or both be greater than 0."
        )
    if width == 0 and (left != 0 or top != 0):
        raise ConfigError(
            "capture.region.left and capture.region.top must be 0 when "
            "capture.region.width and capture.region.height are 0."
        )
    return CaptureConfig(
        monitor=_integer(sec, "monitor", "capture", 0, 64),
        region=RegionConfig(left=left, top=top, width=width, height=height),
        scale=_number(sec, "scale", "capture", 0.1, 1.0),
        fps_cap=_number(sec, "fps_cap", "capture", 5.0, 20.0),
    )


def _build_hsv(sec: dict[str, Any], template: dict[str, Any]) -> HsvConfig:
    _check_unknown(sec, template, "detection.hsv")
    hsv = HsvConfig(
        red_h_low_1=_integer(sec, "red_h_low_1", "detection.hsv", 0, 180),
        red_h_high_1=_integer(sec, "red_h_high_1", "detection.hsv", 0, 180),
        red_s_min=_integer(sec, "red_s_min", "detection.hsv", 0, 255),
        red_v_min=_integer(sec, "red_v_min", "detection.hsv", 0, 255),
        red_h_low_2=_integer(sec, "red_h_low_2", "detection.hsv", 0, 180),
        red_h_high_2=_integer(sec, "red_h_high_2", "detection.hsv", 0, 180),
        brown_h_low=_integer(sec, "brown_h_low", "detection.hsv", 0, 180),
        brown_h_high=_integer(sec, "brown_h_high", "detection.hsv", 0, 180),
        brown_s_min=_integer(sec, "brown_s_min", "detection.hsv", 0, 255),
        brown_v_min=_integer(sec, "brown_v_min", "detection.hsv", 0, 255),
        brown_v_max=_integer(sec, "brown_v_max", "detection.hsv", 0, 255),
    )
    if hsv.red_h_low_1 > hsv.red_h_high_1:
        raise ConfigError("detection.hsv.red_h_low_1 must not be greater than red_h_high_1.")
    if hsv.red_h_low_2 > hsv.red_h_high_2:
        raise ConfigError("detection.hsv.red_h_low_2 must not be greater than red_h_high_2.")
    if hsv.brown_h_low > hsv.brown_h_high:
        raise ConfigError("detection.hsv.brown_h_low must not be greater than brown_h_high.")
    if hsv.brown_v_min > hsv.brown_v_max:
        raise ConfigError("detection.hsv.brown_v_min must not be greater than brown_v_max.")
    return hsv


def _build_ignore_rects(sec: dict[str, Any]) -> tuple[tuple[int, int, int, int], ...]:
    raw = sec.get("ignore_rects")
    if not isinstance(raw, list):
        raise ConfigError("Option 'detection.ignore_rects' must be a list of rectangles.")
    rects: list[tuple[int, int, int, int]] = []
    for index, item in enumerate(raw):
        path = f"detection.ignore_rects[{index}]"
        if not isinstance(item, dict):
            raise ConfigError(f"Option '{path}' must be an object with x, y, width and height.")
        _check_unknown(
            item,
            {"x": 0, "y": 0, "width": 0, "height": 0},
            path,
        )
        x = _integer(item, "x", path, 0, 100000)
        y = _integer(item, "y", path, 0, 100000)
        width = _integer(item, "width", path, 1, 100000)
        height = _integer(item, "height", path, 1, 100000)
        rects.append((x, y, width, height))
    return tuple(rects)


def _build_detection(sec: dict[str, Any]) -> DetectionConfig:
    template = DEFAULT_CONFIG["detection"]
    _check_unknown(sec, template, "detection")
    hsv_sec = _object(sec, "hsv", "detection")
    detection = DetectionConfig(
        hsv=_build_hsv(hsv_sec, template["hsv"]),
        roi_size_px=_integer(sec, "roi_size_px", "detection", 32, 4096),
        lost_frames_before_full_scan=_integer(
            sec, "lost_frames_before_full_scan", "detection", 1, 120
        ),
        min_contour_area=_number(sec, "min_contour_area", "detection", 0.0, 100000.0),
        max_contour_area=_number(sec, "max_contour_area", "detection", 0.1, 100000.0),
        min_aspect_ratio=_number(sec, "min_aspect_ratio", "detection", 0.01, 100.0),
        max_aspect_ratio=_number(sec, "max_aspect_ratio", "detection", 0.01, 100.0),
        min_fill_ratio=_number(sec, "min_fill_ratio", "detection", 0.0, 1.0),
        min_red_solidity=_number(sec, "min_red_solidity", "detection", 0.0, 1.0),
        brown_pad_px=_integer(sec, "brown_pad_px", "detection", 0, 100),
        min_brown_pixels=_integer(sec, "min_brown_pixels", "detection", 0, 100000),
        min_brown_ratio=_number(sec, "min_brown_ratio", "detection", 0.0, 1.0),
        min_fur_contact_ratio=_number(sec, "min_fur_contact_ratio", "detection", 0.0, 1.0),
        min_top_fur_ratio=_number(sec, "min_top_fur_ratio", "detection", 0.0, 1.0),
        confirm_frames=_integer(sec, "confirm_frames", "detection", 1, 60),
        confirm_radius_px=_number(sec, "confirm_radius_px", "detection", 0.0, 4096.0),
        ignore_rects=_build_ignore_rects(sec),
    )
    if detection.min_contour_area > detection.max_contour_area:
        raise ConfigError("detection.min_contour_area must not be greater than max_contour_area.")
    if detection.min_aspect_ratio > detection.max_aspect_ratio:
        raise ConfigError("detection.min_aspect_ratio must not be greater than max_aspect_ratio.")
    return detection


def _build_input(sec: dict[str, Any]) -> InputConfig:
    template = DEFAULT_CONFIG["input"]
    _check_unknown(sec, template, "input")
    keys_sec = _object(sec, "keys", "input")
    _check_unknown(keys_sec, template["keys"], "input.keys")
    up = _string(keys_sec, "up", "input.keys")
    down = _string(keys_sec, "down", "input.keys")
    left = _string(keys_sec, "left", "input.keys")
    right = _string(keys_sec, "right", "input.keys")
    names = [up.lower(), down.lower(), left.lower(), right.lower()]
    if len(set(names)) != len(names):
        raise ConfigError("input.keys.up, down, left and right must use four different keys.")

    tame_sec = _object(sec, "tame", "input")
    _check_unknown(tame_sec, template["tame"], "input.tame")
    kind = _string(tame_sec, "type", "input.tame").lower()
    if kind not in ("key", "mouse"):
        raise ConfigError("input.tame.type must be 'key' or 'mouse'.")
    tame_key = _string(tame_sec, "key", "input.tame")
    if kind == "key" and tame_key.lower() in names:
        raise ConfigError("input.tame.key must not be the same as a movement key.")
    mouse_button = _string(tame_sec, "mouse_button", "input.tame").lower()
    if mouse_button not in ("left", "right", "middle"):
        raise ConfigError("input.tame.mouse_button must be 'left', 'right' or 'middle'.")

    click_x_raw = tame_sec.get("click_x")
    click_y_raw = tame_sec.get("click_y")
    if (click_x_raw is None) != (click_y_raw is None):
        raise ConfigError(
            "input.tame.click_x and input.tame.click_y must both be null or both be whole numbers."
        )
    click_x: Optional[int] = None
    click_y: Optional[int] = None
    if click_x_raw is not None:
        if (
            isinstance(click_x_raw, bool)
            or not isinstance(click_x_raw, int)
            or isinstance(click_y_raw, bool)
            or not isinstance(click_y_raw, int)
        ):
            raise ConfigError(
                "input.tame.click_x and input.tame.click_y must both be null or both be whole numbers."
            )
        click_x = click_x_raw
        click_y = click_y_raw

    return InputConfig(
        up=up,
        down=down,
        left=left,
        right=right,
        tame=TameBinding(
            kind=kind,
            key=tame_key,
            mouse_button=mouse_button,
            click_x=click_x,
            click_y=click_y,
        ),
    )


def _build_patrol(sec: dict[str, Any]) -> PatrolConfig:
    template = DEFAULT_CONFIG["patrol"]
    _check_unknown(sec, template, "patrol")
    interval_min = _number(sec, "interval_min_seconds", "patrol", 0.05, 10.0)
    interval_max = _number(sec, "interval_max_seconds", "patrol", 0.05, 10.0)
    if interval_max < interval_min:
        raise ConfigError("patrol.interval_max_seconds must not be less than interval_min_seconds.")
    tap_min = _number(sec, "tap_min_seconds", "patrol", 0.01, 5.0)
    tap_max = _number(sec, "tap_max_seconds", "patrol", 0.01, 5.0)
    if tap_max < tap_min:
        raise ConfigError("patrol.tap_max_seconds must not be less than tap_min_seconds.")
    return PatrolConfig(
        interval_min_seconds=interval_min,
        interval_max_seconds=interval_max,
        tap_min_seconds=tap_min,
        tap_max_seconds=tap_max,
        diagonal_chance=_number(sec, "diagonal_chance", "patrol", 0.0, 1.0),
    )


def _build_approach(sec: dict[str, Any]) -> ApproachConfig:
    template = DEFAULT_CONFIG["approach"]
    _check_unknown(sec, template, "approach")
    tame_range = _number(sec, "tame_range_px", "approach", 0.5, 5000.0)
    deadzone = _number(sec, "axis_deadzone_px", "approach", 0.0, 5000.0)
    if deadzone >= tame_range:
        raise ConfigError("approach.axis_deadzone_px must be smaller than approach.tame_range_px.")
    return ApproachConfig(tame_range_px=tame_range, axis_deadzone_px=deadzone)


def _build_verify(sec: dict[str, Any]) -> VerifyConfig:
    template = DEFAULT_CONFIG["verify"]
    _check_unknown(sec, template, "verify")
    minimum = _number(sec, "min_seconds", "verify", 0.1, 30.0)
    maximum = _number(sec, "max_seconds", "verify", 0.1, 30.0)
    if maximum < minimum:
        raise ConfigError("verify.max_seconds must not be less than verify.min_seconds.")
    return VerifyConfig(
        min_seconds=minimum,
        max_seconds=maximum,
        stationary_radius_px=_number(sec, "stationary_radius_px", "verify", 0.5, 5000.0),
    )


def _build_tame(sec: dict[str, Any]) -> TameConfig:
    template = DEFAULT_CONFIG["tame"]
    _check_unknown(sec, template, "tame")
    press = _number(sec, "press_seconds", "tame", 0.02, 2.0)
    wait_min = _number(sec, "wait_min_seconds", "tame", 0.05, 10.0)
    wait_max = _number(sec, "wait_max_seconds", "tame", 0.05, 10.0)
    if wait_max < wait_min:
        raise ConfigError("tame.wait_max_seconds must not be less than tame.wait_min_seconds.")
    if wait_min < press:
        raise ConfigError("tame.wait_min_seconds must be at least tame.press_seconds.")
    return TameConfig(press_seconds=press, wait_min_seconds=wait_min, wait_max_seconds=wait_max)


def _build_recover(sec: dict[str, Any]) -> RecoverConfig:
    template = DEFAULT_CONFIG["recover"]
    _check_unknown(sec, template, "recover")
    return RecoverConfig(pause_seconds=_number(sec, "pause_seconds", "recover", 0.0, 10.0))


def _build_overlay(sec: dict[str, Any]) -> OverlayConfig:
    template = DEFAULT_CONFIG["overlay"]
    _check_unknown(sec, template, "overlay")
    return OverlayConfig(
        enabled=_boolean(sec, "enabled", "overlay"),
        show_roi=_boolean(sec, "show_roi", "overlay"),
    )


def _build_config(data: dict[str, Any]) -> Config:
    _check_unknown(data, DEFAULT_CONFIG, "")
    return Config(
        capture=_build_capture(_object(data, "capture", "config")),
        detection=_build_detection(_object(data, "detection", "config")),
        input=_build_input(_object(data, "input", "config")),
        patrol=_build_patrol(_object(data, "patrol", "config")),
        approach=_build_approach(_object(data, "approach", "config")),
        verify=_build_verify(_object(data, "verify", "config")),
        tame=_build_tame(_object(data, "tame", "config")),
        recover=_build_recover(_object(data, "recover", "config")),
        overlay=_build_overlay(_object(data, "overlay", "config")),
        start_delay_seconds=_number(data, "start_delay_seconds", "config", 0.0, 30.0),
    )


def load_config(path: Path) -> Config:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"Could not read config file '{path}': {exc}") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"The config file '{path}' has a JSON error at line {exc.lineno}, "
            f"column {exc.colno}: {exc.msg}."
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"The config file '{path}' must contain a JSON object.")
    merged = _deep_merge(DEFAULT_CONFIG, raw)
    return _build_config(merged)


# ---------------------------------------------------------------------------
# Vision: red nose + brown fur validation, then ROI tracking
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Target:
    """A detected reindeer nose in downscaled (work frame) coordinates."""

    x: float
    y: float
    area: float
    aspect: float
    brown_ratio: float
    bbox: tuple[int, int, int, int]


@dataclass(frozen=True)
class DetectionResult:
    """One scan result from the tracker."""

    target: Optional[Target]
    lock_lost: bool = False
    used_roi: bool = False
    used_full_scan: bool = False
    missed_frames: int = 0
    roi_box: Optional[tuple[int, int, int, int]] = None
    pending_target: Optional[Target] = None
    pending_streak: int = 0
    confirm_needed: int = 0


def _scan_mode_label(result: DetectionResult, lost_after: int) -> str:
    """Short lock/scan mode text shared by the debug preview and overlay."""
    if result.lock_lost:
        return "LOST -> FULL SCAN"
    if result.used_roi:
        if result.target is not None:
            return "ROI LOCK"
        return f"ROI MISS {result.missed_frames}/{lost_after}"
    if result.used_full_scan:
        if result.pending_target is not None:
            needed = max(1, result.confirm_needed)
            return f"CHECKING {result.pending_streak}/{needed}"
        return "FULL SCAN"
    return "-"


class ReindeerDetector:
    """Fast HSV nose detector.  All coordinates and areas are in work pixels."""

    def __init__(self, cfg: DetectionConfig):
        self._cfg = cfg
        self._red1_lo = np.zeros(3, dtype=np.uint8)
        self._red1_hi = np.zeros(3, dtype=np.uint8)
        self._red2_lo = np.zeros(3, dtype=np.uint8)
        self._red2_hi = np.zeros(3, dtype=np.uint8)
        self._brown_lo = np.zeros(3, dtype=np.uint8)
        self._brown_hi = np.zeros(3, dtype=np.uint8)
        self.update_config(cfg)

    def update_config(self, cfg: DetectionConfig) -> None:
        """Apply new thresholds without rebuilding the tracker."""
        h = cfg.hsv
        self._cfg = cfg
        self._red1_lo = np.array([h.red_h_low_1, h.red_s_min, h.red_v_min], dtype=np.uint8)
        self._red1_hi = np.array([h.red_h_high_1, 255, 255], dtype=np.uint8)
        self._red2_lo = np.array([h.red_h_low_2, h.red_s_min, h.red_v_min], dtype=np.uint8)
        self._red2_hi = np.array([h.red_h_high_2, 255, 255], dtype=np.uint8)
        self._brown_lo = np.array([h.brown_h_low, h.brown_s_min, h.brown_v_min], dtype=np.uint8)
        self._brown_hi = np.array([h.brown_h_high, 255, h.brown_v_max], dtype=np.uint8)

    def detect(
        self,
        hsv: np.ndarray,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        reference_xy: tuple[float, float],
    ) -> Optional[Target]:
        """Find the red nose that is nearest to reference_xy.

        Red blobs must have a compact round/oval bounding box and a plausible
        area.  A red blob passes only when brown fur touches the nose border
        and brown fur sits above the nose.  This rejects apples, berries,
        red UI, and wide red health bars.  Rectangles in ignore_rects are
        blanked before the search.
        """
        cfg = self._cfg
        roi = hsv[y0:y1, x0:x1]
        roi_h, roi_w = roi.shape[:2]
        if roi_h <= 0 or roi_w <= 0:
            return None

        red = cv2.bitwise_or(
            cv2.inRange(roi, self._red1_lo, self._red1_hi),
            cv2.inRange(roi, self._red2_lo, self._red2_hi),
        )
        for gx, gy, gw, gh in cfg.ignore_rects:
            ix0 = max(0, gx - x0)
            iy0 = max(0, gy - y0)
            ix1 = min(roi_w, gx + gw - x0)
            iy1 = min(roi_h, gy + gh - y0)
            if ix1 > ix0 and iy1 > iy0:
                red[iy0:iy1, ix0:ix1] = 0
        contours, _ = cv2.findContours(red, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None

        plausible: list[tuple[np.ndarray, float, float, int, int, int, int]] = []
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < cfg.min_contour_area or area > cfg.max_contour_area:
                continue
            bx, by, bw, bh = cv2.boundingRect(contour)
            if bw <= 0 or bh <= 0:
                continue
            aspect = bw / float(bh)
            if aspect < cfg.min_aspect_ratio or aspect > cfg.max_aspect_ratio:
                continue
            fill_ratio = area / float(bw * bh)
            if fill_ratio < cfg.min_fill_ratio:
                continue
            # Reject hollow rings and thin outlines: measure the real red pixels
            # inside the contour, not just the filled contour area.
            local = np.zeros((bh, bw), dtype=np.uint8)
            shifted = contour.copy()
            shifted[:, :, 0] -= bx
            shifted[:, :, 1] -= by
            cv2.drawContours(local, [shifted], -1, 255, thickness=cv2.FILLED)
            inside = int(cv2.countNonZero(cv2.bitwise_and(red[by : by + bh, bx : bx + bw], local)))
            if inside / max(area, 1.0) < cfg.min_red_solidity:
                continue
            plausible.append((contour, area, aspect, bx, by, bw, bh))
        if not plausible:
            return None

        # Only build the brown mask after at least one red blob has a valid shape.
        brown = cv2.inRange(roi, self._brown_lo, self._brown_hi)
        pad = cfg.brown_pad_px
        ring_kernel = np.ones((3, 3), dtype=np.uint8)
        best: Optional[Target] = None
        best_rank = float("inf")

        for contour, area, aspect, bx, by, bw, bh in plausible:
            px0 = max(0, bx - pad)
            py0 = max(0, by - pad)
            px1 = min(roi_w, bx + bw + pad)
            py1 = min(roi_h, by + bh + pad)
            pw = px1 - px0
            ph = py1 - py0
            if pw <= 0 or ph <= 0:
                continue

            local_mask = np.zeros((ph, pw), dtype=np.uint8)
            shifted = contour.copy()
            shifted[:, :, 0] -= px0 - bx
            shifted[:, :, 1] -= py0 - by
            cv2.drawContours(local_mask, [shifted], -1, 255, thickness=cv2.FILLED)

            surround_area = pw * ph - int(cv2.countNonZero(local_mask))
            if surround_area <= 0:
                continue
            brown_patch = brown[py0:py1, px0:px1]
            brown_pixels = int(
                cv2.countNonZero(cv2.bitwise_and(brown_patch, cv2.bitwise_not(local_mask)))
            )
            if brown_pixels < cfg.min_brown_pixels:
                continue
            brown_ratio = brown_pixels / float(surround_area)
            if brown_ratio < cfg.min_brown_ratio:
                continue

            # Fur must touch the nose border (a red blob on bare ground fails).
            ring = cv2.subtract(cv2.dilate(local_mask, ring_kernel), local_mask)
            ring_pixels = int(cv2.countNonZero(ring))
            if ring_pixels > 0:
                contact = int(cv2.countNonZero(cv2.bitwise_and(brown_patch, ring)))
                if contact / float(ring_pixels) < cfg.min_fur_contact_ratio:
                    continue

            # Fur must also sit above the nose, not only below it.
            top_height = by - py0
            if top_height > 0:
                top_pixels = int(cv2.countNonZero(brown_patch[:top_height, :]))
                if top_pixels / float(top_height * pw) < cfg.min_top_fur_ratio:
                    continue

            cx = x0 + bx + bw * 0.5
            cy = y0 + by + bh * 0.5
            # Closest candidate wins, with a small bonus for stronger fur match.
            rank = math.hypot(cx - reference_xy[0], cy - reference_xy[1]) - 6.0 * min(
                brown_ratio, 0.5
            )
            if rank < best_rank:
                best_rank = rank
                best = Target(
                    x=cx,
                    y=cy,
                    area=area,
                    aspect=aspect,
                    brown_ratio=brown_ratio,
                    bbox=(x0 + bx, y0 + by, bw, bh),
                )
        return best


class ReindeerTracker:
    """Full scan first, then a 300x300 work-pixel ROI while locked.

    A full-scan candidate must appear at nearly the same spot for
    confirm_frames consecutive frames before the tracker locks onto it.
    """

    def __init__(
        self,
        detector: ReindeerDetector,
        roi_size: int,
        lost_after: int,
        confirm_frames: int = 1,
        confirm_radius: float = 0.0,
    ):
        self.detector = detector
        self.roi_size = roi_size
        self.lost_after = lost_after
        self.confirm_frames = max(1, int(confirm_frames))
        self.confirm_radius = float(confirm_radius)
        self.last_xy: Optional[tuple[float, float]] = None
        self.missed_frames = 0
        self._pending_xy: Optional[tuple[float, float]] = None
        self._pending_hits = 0

    def update_config(self, cfg: DetectionConfig) -> None:
        self.detector.update_config(cfg)
        self.roi_size = cfg.roi_size_px
        self.lost_after = cfg.lost_frames_before_full_scan
        self.confirm_frames = max(1, int(cfg.confirm_frames))
        self.confirm_radius = float(cfg.confirm_radius_px)
        self._pending_xy = None
        self._pending_hits = 0

    def reset(self) -> None:
        self.last_xy = None
        self.missed_frames = 0
        self._pending_xy = None
        self._pending_hits = 0

    def _roi_box(
        self, cx: float, cy: float, frame_w: int, frame_h: int
    ) -> tuple[int, int, int, int]:
        """Return a clamped roi_size x roi_size box around (cx, cy)."""
        size = self.roi_size
        half = size // 2
        x0 = int(round(cx)) - half
        if x0 > frame_w - size:
            x0 = frame_w - size
        if x0 < 0:
            x0 = 0
        y0 = int(round(cy)) - half
        if y0 > frame_h - size:
            y0 = frame_h - size
        if y0 < 0:
            y0 = 0
        return x0, y0, min(frame_w, x0 + size), min(frame_h, y0 + size)

    def _full_scan(
        self, hsv: np.ndarray, frame_w: int, frame_h: int, center: tuple[float, float]
    ) -> tuple[Optional[Target], Optional[Target], int]:
        """Return (confirmed_target, pending_target, streak) for one full scan."""
        target = self.detector.detect(hsv, 0, 0, frame_w, frame_h, center)
        if target is None:
            self._pending_xy = None
            self._pending_hits = 0
            return None, None, 0
        if self._pending_xy is not None and math.hypot(
            target.x - self._pending_xy[0], target.y - self._pending_xy[1]
        ) <= self.confirm_radius:
            self._pending_hits += 1
        else:
            self._pending_hits = 1
        self._pending_xy = (target.x, target.y)
        if self._pending_hits >= self.confirm_frames:
            return target, None, self._pending_hits
        return None, target, self._pending_hits

    def update(self, hsv: np.ndarray) -> DetectionResult:
        frame_h, frame_w = hsv.shape[:2]
        center = (frame_w * 0.5, frame_h * 0.5)

        if self.last_xy is not None:
            x0, y0, x1, y1 = self._roi_box(self.last_xy[0], self.last_xy[1], frame_w, frame_h)
            box = (x0, y0, x1, y1)
            target = self.detector.detect(hsv, x0, y0, x1, y1, self.last_xy)
            if target is not None:
                self.last_xy = (target.x, target.y)
                self.missed_frames = 0
                return DetectionResult(target=target, used_roi=True, roi_box=box)

            self.missed_frames += 1
            if self.missed_frames < self.lost_after:
                return DetectionResult(
                    target=None,
                    used_roi=True,
                    missed_frames=self.missed_frames,
                    roi_box=box,
                )

            # Lost for lost_after consecutive frames: fall back to a full scan.
            missed = self.missed_frames
            self.last_xy = None
            self.missed_frames = 0
            target, pending, hits = self._full_scan(hsv, frame_w, frame_h, center)
            if target is not None:
                self.last_xy = (target.x, target.y)
                self._pending_xy = None
                self._pending_hits = 0
            return DetectionResult(
                target=target,
                lock_lost=True,
                used_roi=False,
                used_full_scan=True,
                missed_frames=missed,
                roi_box=None,
                pending_target=pending,
                pending_streak=hits,
                confirm_needed=self.confirm_frames,
            )

        target, pending, hits = self._full_scan(hsv, frame_w, frame_h, center)
        if target is not None:
            self.last_xy = (target.x, target.y)
            self.missed_frames = 0
            self._pending_xy = None
            self._pending_hits = 0
            return DetectionResult(
                target=target, lock_lost=False, used_roi=False, used_full_scan=True
            )
        return DetectionResult(
            target=None,
            lock_lost=False,
            used_roi=False,
            used_full_scan=True,
            pending_target=pending,
            pending_streak=hits,
            confirm_needed=self.confirm_frames,
        )


# ---------------------------------------------------------------------------
# Safe input control
# ---------------------------------------------------------------------------

def _load_pynput() -> tuple[Any, Any]:
    """Import pynput lazily so detection code can run without a display."""
    try:
        from pynput import keyboard, mouse
    except Exception as exc:
        raise RuntimeError(
            "pynput could not start. Run through run_bot.bat, keep the desktop "
            "session unlocked, and check that security software does not block input hooks."
        ) from exc
    return keyboard, mouse


class InputController:
    """Sends keyboard/mouse input and guarantees that held keys can be released.

    A token is 'up', 'down', 'left', 'right' or 'tame'.  Only one physical key
    is assigned to each token, so releasing a token never releases another
    action by mistake.
    """

    def __init__(self, cfg: InputConfig):
        kb, mouse = _load_pynput()
        self._kb = kb.Controller()
        self._mouse = mouse.Controller()
        self._lock = threading.RLock()
        self._disabled = False
        self._resolved: dict[str, Any] = {}

        for token, name in (
            ("up", cfg.up),
            ("down", cfg.down),
            ("left", cfg.left),
            ("right", cfg.right),
        ):
            self._resolved[token] = self._resolve_key(kb, name, f"input.keys.{token}")

        self._tame_button: Any = None
        key_tokens = list(MOVE_TOKENS)
        if cfg.tame.kind == "key":
            self._resolved[TAME_TOKEN] = self._resolve_key(kb, cfg.tame.key, "input.tame.key")
            key_tokens.append(TAME_TOKEN)
        else:
            button = getattr(mouse.Button, cfg.tame.mouse_button, None)
            if button is None:
                raise ConfigError(
                    f"Unknown mouse button '{cfg.tame.mouse_button}' in input.tame.mouse_button."
                )
            self._tame_button = button

        seen: dict[tuple[str, str], str] = {}
        for token in key_tokens:
            ident = self._key_identity(kb, self._resolved[token])
            if ident in seen:
                label = "input.tame.key" if token == TAME_TOKEN else f"input.keys.{token}"
                raise ConfigError(f"{seen[ident]} and {label} use the same key. Use different keys.")
            seen[ident] = "input.tame.key" if token == TAME_TOKEN else f"input.keys.{token}"

        if cfg.tame.click_x is not None and cfg.tame.click_y is not None:
            self._click_position: Optional[tuple[int, int]] = (cfg.tame.click_x, cfg.tame.click_y)
        else:
            self._click_position = None

        self._held_keys: dict[str, Any] = {}
        self._held_mouse: dict[str, Any] = {}
        self._release_at: dict[str, float] = {}

    @staticmethod
    def _resolve_key(kb: Any, name: str, path: str) -> Any:
        cleaned = name.strip()
        if len(cleaned) == 1:
            return kb.KeyCode.from_char(cleaned.lower())
        attr = cleaned.lower()
        key = getattr(kb.Key, attr, None)
        if key is None or attr.startswith("_"):
            raise ConfigError(
                f"Unknown key name '{name}' in {path}. Use one character or a name such as 'space', 'enter' or 'tab'."
            )
        return key

    @staticmethod
    def _key_identity(kb: Any, key: Any) -> tuple[str, str]:
        if isinstance(key, kb.KeyCode):
            return "char", str(key.char)
        return "key", str(key)

    def _press_key_locked(self, token: str, key: Any) -> None:
        self._kb.press(key)
        self._held_keys[token] = key

    def _release_token_locked(self, token: str) -> None:
        key = self._held_keys.pop(token, None)
        if key is not None:
            try:
                self._kb.release(key)
            except Exception:
                pass
        button = self._held_mouse.pop(token, None)
        if button is not None:
            try:
                self._mouse.release(button)
            except Exception:
                pass
        self._release_at.pop(token, None)

    def _release_all_locked(self) -> None:
        for token in list(self._held_keys) + [t for t in self._held_mouse if t not in self._held_keys]:
            self._release_token_locked(token)
        self._held_keys.clear()
        self._held_mouse.clear()
        self._release_at.clear()

    def pulse_movement(self, tokens: set[str], now: float, duration: float) -> None:
        """Press movement keys and release them automatically at now + duration."""
        with self._lock:
            if self._disabled:
                return
            for token in tokens:
                if token not in MOVE_TOKENS:
                    raise ValueError(f"Unknown movement token: {token}")
                key = self._resolved[token]
                if token not in self._held_keys:
                    self._press_key_locked(token, key)
                self._release_at[token] = now + duration

    def pulse_tame(self, now: float, duration: float) -> None:
        """Press the tame key or mouse button and release it after duration."""
        with self._lock:
            if self._disabled:
                return
            if TAME_TOKEN in self._held_keys or TAME_TOKEN in self._held_mouse:
                return
            if self._tame_button is None:
                self._press_key_locked(TAME_TOKEN, self._resolved[TAME_TOKEN])
            else:
                if self._click_position is not None:
                    self._mouse.position = self._click_position
                self._mouse.press(self._tame_button)
                self._held_mouse[TAME_TOKEN] = self._tame_button
            self._release_at[TAME_TOKEN] = now + duration

    def set_movement(self, tokens: set[str], now: float) -> None:
        """Hold exactly the requested movement tokens; release the others."""
        del now  # Kept for a uniform input interface.
        with self._lock:
            if self._disabled:
                return
            desired = set(tokens)
            # Release old directions first, then press the new ones.
            for token in MOVE_TOKENS:
                if token not in desired and token in self._held_keys:
                    self._release_token_locked(token)
            for token in MOVE_TOKENS:
                if token in desired:
                    if token not in self._held_keys:
                        self._press_key_locked(token, self._resolved[token])
                    self._release_at.pop(token, None)
            for token in list(self._release_at):
                if token in MOVE_TOKENS:
                    self._release_at.pop(token, None)

    def update(self, now: float) -> None:
        """Release keys/buttons whose pulse deadline has passed."""
        with self._lock:
            if not self._release_at:
                return
            for token in [t for t, deadline in self._release_at.items() if deadline <= now]:
                self._release_token_locked(token)

    def release_all(self) -> None:
        """Immediately release every held key and mouse button."""
        with self._lock:
            self._release_all_locked()

    def emergency_stop(self) -> None:
        """Release everything and block every later press."""
        with self._lock:
            self._disabled = True
            self._release_all_locked()

    def close(self) -> None:
        """Final safety cleanup when the bot exits."""
        self.emergency_stop()


class KillSwitch:
    """Global F8 listener.  It releases input before it signals the main loop."""

    def __init__(self, stop_event: threading.Event, controller: InputController):
        self._stop_event = stop_event
        self._controller = controller
        self._kb: Any = None
        self._listener: Any = None
        self.reason = ""

    def start(self) -> None:
        kb, _ = _load_pynput()
        self._kb = kb
        self._listener = kb.Listener(on_press=self._on_press)
        self._listener.daemon = True
        self._listener.start()

    def _on_press(self, key: Any) -> None:
        if self._kb is not None and key == self._kb.Key.f8:
            self._trigger()

    def _trigger(self) -> None:
        if self._stop_event.is_set():
            return
        self.reason = "F8 pressed"
        self._controller.emergency_stop()
        self._stop_event.set()

    def stop(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Screen capture
# ---------------------------------------------------------------------------

class ScreenCapture:
    """mss-backed capture region.  Grab returns a BGR view before downscaling."""

    def __init__(self, cfg: CaptureConfig, mss_module: Any = mss):
        self.width = 0
        self.height = 0
        self.work_size = (1, 1)
        try:
            self._sct = mss_module.mss()
        except Exception as exc:
            raise RuntimeError(f"Screen capture could not start: {exc}") from exc

        try:
            monitors = self._sct.monitors
            if cfg.monitor < 0 or cfg.monitor >= len(monitors):
                highest = len(monitors) - 1
                raise ConfigError(
                    f"capture.monitor is {cfg.monitor}, but only monitors 0..{highest} are available. "
                    "Use 1 for the primary monitor."
                )
            mon = monitors[cfg.monitor]
            reg = cfg.region
            if reg.width == 0 and reg.height == 0:
                bounds = {
                    "left": int(mon["left"]),
                    "top": int(mon["top"]),
                    "width": int(mon["width"]),
                    "height": int(mon["height"]),
                }
            else:
                mon_w = int(mon["width"])
                mon_h = int(mon["height"])
                if reg.left + reg.width > mon_w or reg.top + reg.height > mon_h:
                    raise ConfigError(
                        "capture.region "
                        f"({reg.left}, {reg.top}, {reg.width}x{reg.height}) is outside "
                        f"monitor {cfg.monitor} ({mon_w}x{mon_h})."
                    )
                bounds = {
                    "left": int(mon["left"]) + reg.left,
                    "top": int(mon["top"]) + reg.top,
                    "width": reg.width,
                    "height": reg.height,
                }
        except Exception:
            self._sct.close()
            raise

        self.bounds = bounds
        self.width = bounds["width"]
        self.height = bounds["height"]
        self.work_size = (
            max(1, int(round(self.width * cfg.scale))),
            max(1, int(round(self.height * cfg.scale))),
        )

    def grab(self) -> np.ndarray:
        shot = self._sct.grab(self.bounds)
        frame = np.asarray(shot)
        # mss gives BGRA; OpenCV uses BGR, so the first three channels are ready.
        return frame[:, :, :3]

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass


def _to_work_frame(frame_bgr: np.ndarray, work_size: tuple[int, int]) -> np.ndarray:
    h, w = frame_bgr.shape[:2]
    if (w, h) == work_size:
        return frame_bgr
    return cv2.resize(frame_bgr, work_size, interpolation=cv2.INTER_AREA)


# ---------------------------------------------------------------------------
# Optional live debug preview with HSV sliders
# ---------------------------------------------------------------------------

class DebugPreview:
    """OpenCV HighGUI preview with trackbars for live threshold tuning.

    It needs an OpenCV build with GUI support.  Normal runs use the headless
    package, so use 'run_bot.bat --debug' (separate .venv-debug) for this mode.
    """

    WINDOW_NAME = "Taming.io Reindeer Tracker - DEBUG"
    _TB_RED_S = "RED S MIN"
    _TB_RED_V = "RED V MIN"
    _TB_RED_WRAP = "RED H WRAP"
    _TB_BROWN_H_LO = "BROWN H MIN"
    _TB_BROWN_H_HI = "BROWN H MAX"
    _TB_BROWN_S = "BROWN S MIN"
    _TB_BROWN_V = "BROWN V MIN"
    _TB_PAD = "BROWN PAD"
    _TB_RATIO = "BROWN RATIO %"

    def __init__(
        self,
        base_detection: DetectionConfig,
        on_change: Callable[[DetectionConfig], None],
    ):
        self._base = base_detection
        self._on_change = on_change
        self._ready = False
        self.closed = False
        self._lost_after = base_detection.lost_frames_before_full_scan
        self._last_time: Optional[float] = None
        self._fps = 0.0
        hsv = base_detection.hsv

        try:
            cv2.namedWindow(self.WINDOW_NAME, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(self.WINDOW_NAME, 660, 520)
            self._add_trackbar(self._TB_RED_S, hsv.red_s_min, 255)
            self._add_trackbar(self._TB_RED_V, hsv.red_v_min, 255)
            self._add_trackbar(self._TB_RED_WRAP, hsv.red_h_high_1, 30)
            self._add_trackbar(self._TB_BROWN_H_LO, hsv.brown_h_low, 60)
            self._add_trackbar(self._TB_BROWN_H_HI, hsv.brown_h_high, 60)
            self._add_trackbar(self._TB_BROWN_S, hsv.brown_s_min, 255)
            self._add_trackbar(self._TB_BROWN_V, hsv.brown_v_min, 255)
            self._add_trackbar(self._TB_PAD, base_detection.brown_pad_px, 30)
            self._add_trackbar(
                self._TB_RATIO, int(round(base_detection.min_brown_ratio * 100.0)), 100
            )
        except (cv2.error, AttributeError) as exc:
            self._destroy_window_quietly()
            raise RuntimeError(
                "--debug needs an OpenCV build that can open windows, but this build cannot. "
                "Use 'run_bot.bat --debug' (it sets up .venv-debug with opencv-python), or "
                "install opencv-python in this interpreter and remove opencv-python-headless."
            ) from exc

        self._ready = True
        self._emit_config()

    def _add_trackbar(self, name: str, initial: int, maximum: int) -> None:
        value = max(0, min(int(initial), maximum))
        cv2.createTrackbar(name, self.WINDOW_NAME, value, maximum, self._on_trackbar)

    def _pos(self, name: str) -> int:
        return int(cv2.getTrackbarPos(name, self.WINDOW_NAME))

    def _on_trackbar(self, _value: int) -> None:
        if self._ready:
            self._emit_config()

    def _emit_config(self) -> None:
        red_s = self._pos(self._TB_RED_S)
        red_v = self._pos(self._TB_RED_V)
        red_wrap = self._pos(self._TB_RED_WRAP)
        brown_h_lo = self._pos(self._TB_BROWN_H_LO)
        brown_h_hi = self._pos(self._TB_BROWN_H_HI)
        if brown_h_lo > brown_h_hi:
            return
        brown_s = self._pos(self._TB_BROWN_S)
        brown_v = self._pos(self._TB_BROWN_V)
        pad = self._pos(self._TB_PAD)
        ratio_percent = self._pos(self._TB_RATIO)

        hsv = replace(
            self._base.hsv,
            red_h_high_1=red_wrap,
            red_h_low_2=180 - red_wrap,
            red_s_min=red_s,
            red_v_min=red_v,
            brown_h_low=brown_h_lo,
            brown_h_high=brown_h_hi,
            brown_s_min=brown_s,
            brown_v_min=brown_v,
        )
        cfg = replace(
            self._base,
            hsv=hsv,
            brown_pad_px=pad,
            min_brown_ratio=ratio_percent / 100.0,
        )
        self._on_change(cfg)

    @staticmethod
    def _draw_text(
        image: np.ndarray, text: str, origin: tuple[int, int], color: tuple[int, int, int], scale: float
    ) -> None:
        cv2.putText(
            image, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 3, cv2.LINE_AA
        )
        cv2.putText(
            image, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA
        )

    def show(self, work_bgr: np.ndarray, result: DetectionResult, state: str) -> None:
        if self.closed:
            return
        now = time.perf_counter()
        if self._last_time is not None:
            delta = now - self._last_time
            if delta > 0.0:
                instant = 1.0 / delta
                self._fps = instant if self._fps == 0.0 else self._fps * 0.9 + instant * 0.1
        self._last_time = now

        h, w = work_bgr.shape[:2]
        if w <= 0 or h <= 0:
            return
        preview_w = 640
        preview_h = max(1, int(round(h * preview_w / float(w))))
        interpolation = cv2.INTER_AREA if preview_w < w else cv2.INTER_LINEAR
        canvas = cv2.resize(work_bgr, (preview_w, preview_h), interpolation=interpolation)
        sx = preview_w / float(w)
        sy = preview_h / float(h)

        if result.roi_box is not None:
            x0, y0, x1, y1 = result.roi_box
            cv2.rectangle(
                canvas,
                (int(round(x0 * sx)), int(round(y0 * sy))),
                (int(round(x1 * sx)) - 1, int(round(y1 * sy)) - 1),
                (0, 200, 255),
                1,
            )

        center = (preview_w // 2, preview_h // 2)
        cv2.drawMarker(canvas, center, (255, 255, 255), cv2.MARKER_CROSS, 12, 1, cv2.LINE_AA)

        if result.target is not None:
            target = result.target
            bx, by, bw, bh = target.bbox
            tx0 = int(round(bx * sx))
            ty0 = int(round(by * sy))
            tx1 = int(round((bx + bw) * sx)) - 1
            ty1 = int(round((by + bh) * sy)) - 1
            tx = int(round(target.x * sx))
            ty = int(round(target.y * sy))
            cv2.line(canvas, center, (tx, ty), (255, 255, 0), 1, cv2.LINE_AA)
            cv2.rectangle(canvas, (tx0, ty0), (tx1, ty1), (0, 255, 0), 1)
            cv2.circle(canvas, (tx, ty), 3, (0, 0, 255), -1, cv2.LINE_AA)

        if result.target is None and result.pending_target is not None:
            pending = result.pending_target
            bx, by, bw, bh = pending.bbox
            cv2.rectangle(
                canvas,
                (int(round(bx * sx)), int(round(by * sy))),
                (int(round((bx + bw) * sx)) - 1, int(round((by + bh) * sy)) - 1),
                (0, 255, 255),
                1,
            )

        mode = _scan_mode_label(result, self._lost_after)
        header = f"{state} | {mode} | {self._fps:4.1f} fps"
        self._draw_text(canvas, header, (8, 20), (255, 255, 255), 0.55)
        if result.target is not None:
            target = result.target
            info = (
                f"area={target.area:.0f} aspect={target.aspect:.2f} "
                f"brown={target.brown_ratio:.2f}  yellow=ROI green=nose"
            )
            self._draw_text(canvas, info, (8, 40), (0, 255, 0), 0.4)
        elif result.pending_target is not None:
            pending = result.pending_target
            info = (
                f"checking {result.pending_streak}/{max(1, result.confirm_needed)} "
                f"area={pending.area:.0f} brown={pending.brown_ratio:.2f}"
            )
            self._draw_text(canvas, info, (8, 40), (0, 255, 255), 0.4)

        cv2.imshow(self.WINDOW_NAME, canvas)
        key = cv2.waitKey(1) & 0xFF
        if key in (27, ord("q")):
            self.closed = True
            return
        try:
            if cv2.getWindowProperty(self.WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                self.closed = True
        except cv2.error:
            self.closed = True

    def _destroy_window_quietly(self) -> None:
        try:
            cv2.destroyWindow(self.WINDOW_NAME)
        except Exception:
            pass
        try:
            cv2.waitKey(1)
        except Exception:
            pass

    def close(self) -> None:
        self.closed = True
        self._destroy_window_quietly()


# ---------------------------------------------------------------------------
# Always-on game overlay (topmost, click-through on Windows)
# ---------------------------------------------------------------------------


class GameOverlay:
    """Topmost transparent overlay drawn over the captured game area.

    It uses tkinter, which is included with normal Windows Python installs.
    On Windows the window is click-through and never takes focus.  It only
    draws green, cyan, gray, white and black pixels, so the tracker never
    mistakes its own drawing for a red nose or brown fur.
    """

    KEY_COLOR = "#010203"
    COLOR_BOX = "#00ff00"
    COLOR_PENDING = "#ffffff"
    COLOR_LINE = "#00ffff"
    COLOR_TEXT = "#ffffff"
    COLOR_LABEL_BG = "#000000"
    COLOR_ROI = "#808080"

    def __init__(
        self,
        bounds: dict[str, int],
        scale: float,
        show_roi: bool = False,
        lost_after: int = 8,
    ):
        if sys.platform != "win32":
            raise RuntimeError("The in-game overlay is only supported on Windows.")
        try:
            import tkinter as tk
        except Exception as exc:
            raise RuntimeError(
                "The game overlay needs tkinter, which this Python does not include. "
                "Use the normal python.org Windows Python, or set overlay.enabled to false."
            ) from exc

        self._tk = tk
        self._scale = float(scale)
        self._lost_after = int(lost_after)
        self._left = int(bounds["left"])
        self._top = int(bounds["top"])
        self._width = max(1, int(bounds["width"]))
        self._height = max(1, int(bounds["height"]))
        self._show_roi = show_roi
        self.closed = False
        self._signature: Any = None

        try:
            root = tk.Tk()
        except Exception as exc:
            raise RuntimeError(f"The game overlay window could not start: {exc}") from exc
        self._root = root
        try:
            root.withdraw()
            root.overrideredirect(True)
            root.configure(bg=self.KEY_COLOR)
            root.attributes("-topmost", True)
            root.attributes("-transparentcolor", self.KEY_COLOR)
            root.geometry(f"{self._width}x{self._height}+{self._left}+{self._top}")
            canvas = tk.Canvas(
                root,
                width=self._width,
                height=self._height,
                bg=self.KEY_COLOR,
                highlightthickness=0,
                borderwidth=0,
            )
            canvas.pack(fill="both", expand=True)
            self._canvas = canvas
            root.update_idletasks()
            self._make_click_through(root)
            root.deiconify()
            root.update_idletasks()
            root.update()
        except Exception as exc:
            try:
                root.destroy()
            except Exception:
                pass
            raise RuntimeError(f"The game overlay window could not start: {exc}") from exc

    @staticmethod
    def _make_click_through(root: Any) -> None:
        """Let mouse clicks pass through the overlay on Windows."""
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            user32.SetWindowLongW.restype = ctypes.c_long
            inner = root.winfo_id()
            hwnd = user32.GetParent(inner) or inner
            gwlexstyle = -20
            style = user32.GetWindowLongW(hwnd, gwlexstyle)
            flags = 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080
            user32.SetWindowLongW(hwnd, gwlexstyle, style | flags)
        except Exception:
            pass

    def _to_screen(self, wx: float, wy: float) -> tuple[int, int]:
        return (
            self._left + int(round(wx / self._scale)),
            self._top + int(round(wy / self._scale)),
        )

    def show(
        self,
        result: Optional[DetectionResult],
        state: str,
        banner: Optional[str] = None,
    ) -> None:
        if self.closed:
            return
        signature = self._signature_for(result, state, banner)
        if signature != self._signature:
            self._signature = signature
            try:
                self._redraw(result, state, banner)
            except Exception:
                self.closed = True
                return
        try:
            self._root.update()
        except Exception:
            self.closed = True

    def _signature_for(
        self,
        result: Optional[DetectionResult],
        state: str,
        banner: Optional[str],
    ) -> tuple[Any, ...]:
        if result is None:
            return (state, banner, None, None, None, None)
        target = result.target
        pending = result.pending_target
        return (
            state,
            banner,
            None if target is None else (target.bbox, round(target.x), round(target.y)),
            None if pending is None else pending.bbox,
            (
                result.used_roi,
                result.used_full_scan,
                result.lock_lost,
                result.missed_frames,
                result.pending_streak,
                result.confirm_needed,
            ),
            result.roi_box if self._show_roi else None,
        )

    def _redraw(
        self,
        result: Optional[DetectionResult],
        state: str,
        banner: Optional[str],
    ) -> None:
        canvas = self._canvas
        canvas.delete("all")
        cx = self._width // 2
        cy = self._height // 2

        if result is not None and self._show_roi and result.roi_box is not None:
            x0, y0, x1, y1 = result.roi_box
            sx0, sy0 = self._to_screen(x0, y0)
            sx1, sy1 = self._to_screen(x1, y1)
            canvas.create_rectangle(sx0, sy0, sx1, sy1, outline=self.COLOR_ROI)

        # Center marker for the capture area.
        canvas.create_line(cx - 9, cy, cx + 9, cy, fill=self.COLOR_LINE, width=1)
        canvas.create_line(cx, cy - 9, cx, cy + 9, fill=self.COLOR_LINE, width=1)

        if result is not None and result.target is not None:
            target = result.target
            bx, by, bw, bh = target.bbox
            x0, y0 = self._to_screen(bx, by)
            x1, y1 = self._to_screen(bx + bw, by + bh)
            canvas.create_rectangle(
                x0 - 2, y0 - 2, x1 + 2, y1 + 2, outline=self.COLOR_BOX, width=2
            )
            tx, ty = self._to_screen(target.x, target.y)
            canvas.create_line(cx, cy, tx, ty, fill=self.COLOR_LINE, width=1)
            canvas.create_oval(
                tx - 5, ty - 5, tx + 5, ty + 5, outline=self.COLOR_BOX, width=2
            )

        if (
            result is not None
            and result.target is None
            and result.pending_target is not None
        ):
            pending = result.pending_target
            bx, by, bw, bh = pending.bbox
            x0, y0 = self._to_screen(bx, by)
            x1, y1 = self._to_screen(bx + bw, by + bh)
            canvas.create_rectangle(
                x0 - 2, y0 - 2, x1 + 2, y1 + 2, outline=self.COLOR_PENDING, width=1
            )

        if banner is not None:
            label = banner
        elif result is None:
            label = f"{state} | F8 = STOP"
        else:
            label = f"{state} | {_scan_mode_label(result, self._lost_after)} | F8 = STOP"
        canvas.create_rectangle(
            4, 4, 14 + int(len(label) * 8.2), 26, fill=self.COLOR_LABEL_BG, outline=""
        )
        canvas.create_text(
            10,
            15,
            anchor="w",
            text=label,
            fill=self.COLOR_TEXT,
            font=("Consolas", 10, "bold"),
        )

    def close(self) -> None:
        self.closed = True
        root = getattr(self, "_root", None)
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
            self._root = None


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------

class State(Enum):
    PATROL = "PATROL"
    APPROACH = "APPROACH"
    TAME = "TAME"
    RECOVER = "RECOVER"


class TamingBot:
    """PATROL -> APPROACH -> TAME -> PATROL, with RECOVER on lock loss."""

    def __init__(
        self,
        config: Config,
        tracker: ReindeerTracker,
        controller: InputController,
        work_size: tuple[int, int],
        source_size: tuple[int, int],
        rng: Optional[random.Random] = None,
    ):
        self.config = config
        self.tracker = tracker
        self.controller = controller
        self.work_size = work_size
        self.source_size = source_size
        self._rng = rng if rng is not None else random.Random()

        self.state = State.PATROL
        self._patrol_next_at = 0.0
        self._recover_until = 0.0
        self._tame_until = 0.0
        self._verify_started_at: Optional[float] = None
        self._verify_origin: Optional[tuple[float, float]] = None
        self._verify_duration = 0.0

    # -- lifecycle ---------------------------------------------------------

    def start(self, now: float) -> None:
        self.state = State.PATROL
        self._reset_verify()
        self._patrol_next_at = now + self._rng.uniform(
            self.config.patrol.interval_min_seconds,
            self.config.patrol.interval_max_seconds,
        )

    def _reset_verify(self) -> None:
        self._verify_started_at = None
        self._verify_origin = None
        self._verify_duration = 0.0

    def _start_verify(self, now: float, target: Target) -> None:
        self._verify_started_at = now
        self._verify_origin = (target.x, target.y)
        self._verify_duration = self._rng.uniform(
            self.config.verify.min_seconds, self.config.verify.max_seconds
        )

    # -- geometry ----------------------------------------------------------

    def _offset_px(self, target: Target) -> tuple[float, float, float]:
        """Return target offset from the capture center in original capture pixels."""
        scale = self.config.capture.scale
        dx = target.x / scale - self.source_size[0] * 0.5
        dy = target.y / scale - self.source_size[1] * 0.5
        return dx, dy, math.hypot(dx, dy)

    def _drift_px(self, target: Target, origin: tuple[float, float]) -> float:
        scale = self.config.capture.scale
        return math.hypot(target.x - origin[0], target.y - origin[1]) / scale

    # -- transitions -------------------------------------------------------

    def _set_state(self, state: State, reason: str) -> None:
        if state is self.state:
            return
        LOG.info("State %s -> %s (%s)", self.state.value, state.value, reason)
        self.state = state

    def _enter_recover(self, now: float) -> None:
        self.controller.release_all()
        self._reset_verify()
        self._recover_until = now + self.config.recover.pause_seconds
        self._set_state(State.RECOVER, "target lock lost")

    def _enter_patrol(self, now: float, reason: str) -> None:
        self.controller.release_all()
        self._reset_verify()
        self._set_state(State.PATROL, reason)
        self._patrol_next_at = now + self._rng.uniform(
            self.config.patrol.interval_min_seconds,
            self.config.patrol.interval_max_seconds,
        )

    def _enter_approach(self, now: float, result: DetectionResult) -> None:
        self.controller.release_all()
        self._reset_verify()
        source = "ROI" if result.used_roi else "full scan"
        self._set_state(State.APPROACH, f"reindeer found by {source}")

    def _enter_tame(self, now: float) -> None:
        self.controller.release_all()
        self._reset_verify()
        self._tame_until = now + self._rng.uniform(
            self.config.tame.wait_min_seconds, self.config.tame.wait_max_seconds
        )
        self._set_state(State.TAME, "target stationary in range")
        self.controller.pulse_tame(now, self.config.tame.press_seconds)

    # -- per-frame update --------------------------------------------------

    def _choose_patrol_pulse(self) -> tuple[set[str], float]:
        patrol = self.config.patrol
        if self._rng.random() < patrol.diagonal_chance:
            sx = self._rng.choice((-1, 1))
            sy = self._rng.choice((-1, 1))
        else:
            sx, sy = self._rng.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))

        tokens: set[str] = set()
        if sx < 0:
            tokens.add("left")
        elif sx > 0:
            tokens.add("right")
        if sy < 0:
            tokens.add("up")
        elif sy > 0:
            tokens.add("down")
        duration = self._rng.uniform(patrol.tap_min_seconds, patrol.tap_max_seconds)
        return tokens, duration

    def step(self, result: DetectionResult, now: float) -> None:
        """Advance the state machine using one scan result and a monotonic time."""
        if self.state is State.PATROL:
            self._step_patrol(result, now)
        elif self.state is State.APPROACH:
            self._step_approach(result, now)
        elif self.state is State.TAME:
            self._step_tame(now)
        else:
            self._step_recover(now)

    def _step_patrol(self, result: DetectionResult, now: float) -> None:
        if result.lock_lost:
            self._enter_recover(now)
            return
        if result.target is not None:
            self._enter_approach(now, result)
            return
        if now >= self._patrol_next_at:
            patrol = self.config.patrol
            tokens, duration = self._choose_patrol_pulse()
            self.controller.pulse_movement(tokens, now, duration)
            self._patrol_next_at = now + duration + self._rng.uniform(
                patrol.interval_min_seconds, patrol.interval_max_seconds
            )

    def _step_approach(self, result: DetectionResult, now: float) -> None:
        if result.lock_lost:
            self._enter_recover(now)
            return
        if result.target is None:
            # ROI lock is still valid for a few frames.  Release held keys at once
            # and restart the pause if the target reappears.
            self.controller.release_all()
            self._reset_verify()
            return

        target = result.target
        approach = self.config.approach
        dx, dy, distance = self._offset_px(target)

        if distance <= approach.tame_range_px:
            self.controller.release_all()
            if self._verify_started_at is None:
                self._start_verify(now, target)
            elif self._verify_origin is not None and self._drift_px(target, self._verify_origin) > (
                self.config.verify.stationary_radius_px
            ):
                # The target moved while we were waiting.  Wait again from here.
                self._start_verify(now, target)
            if (
                self._verify_started_at is not None
                and now - self._verify_started_at >= self._verify_duration
            ):
                self._enter_tame(now)
            return

        self._reset_verify()
        desired: set[str] = set()
        if dx > approach.axis_deadzone_px:
            desired.add("right")
        elif dx < -approach.axis_deadzone_px:
            desired.add("left")
        if dy > approach.axis_deadzone_px:
            desired.add("down")
        elif dy < -approach.axis_deadzone_px:
            desired.add("up")
        if not desired:
            # Both axes can be below the deadzone while the total distance is
            # still larger than the taming range.  Push on the dominant axis.
            if abs(dx) >= abs(dy):
                desired.add("right" if dx >= 0.0 else "left")
            else:
                desired.add("down" if dy >= 0.0 else "up")
        self.controller.set_movement(desired, now)

    def _step_tame(self, now: float) -> None:
        if now >= self._tame_until:
            self._enter_patrol(now, "tame action finished")

    def _step_recover(self, now: float) -> None:
        if now >= self._recover_until:
            self._enter_patrol(now, "recover pause finished")


# ---------------------------------------------------------------------------
# Main loop and entry point
# ---------------------------------------------------------------------------

def _enable_windows_dpi_awareness() -> None:
    """Align mss and pynput coordinates on Windows displays with scaling."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
    except Exception:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _wait_start_delay(
    stop_event: threading.Event,
    seconds: float,
    overlay: Optional[GameOverlay] = None,
) -> bool:
    """Wait for the user to focus the game.  Returns False if stopped early."""
    if seconds <= 0.0:
        return not stop_event.is_set()
    end = time.perf_counter() + seconds
    last_shown: Optional[int] = None
    while not stop_event.is_set():
        remaining = end - time.perf_counter()
        if remaining <= 0.0:
            return True
        count = int(math.ceil(remaining))
        if count != last_shown:
            last_shown = count
            LOG.info(
                "Input starts in %d second(s). Focus the Taming.io window. Press F8 to stop.",
                count,
            )
            if overlay is not None and not overlay.closed:
                overlay.show(
                    None,
                    "STARTING",
                    banner=f"STARTING IN {count}s | Focus Taming.io | F8 = STOP",
                )
        stop_event.wait(min(0.05, max(0.0, remaining)))
    return False


def _run_loop(
    config: Config,
    capture: ScreenCapture,
    tracker: ReindeerTracker,
    controller: InputController,
    stop_event: threading.Event,
    debug: Optional[DebugPreview],
    overlay: Optional[GameOverlay] = None,
) -> str:
    """Run capture and control until stopped.  Returns a non-empty reason if the debug window closed."""
    period = 1.0 / config.capture.fps_cap
    work_size = capture.work_size
    source_size = (capture.width, capture.height)

    bot = TamingBot(config, tracker, controller, work_size, source_size)
    next_frame_at = time.perf_counter()
    bot.start(next_frame_at)

    while not stop_event.is_set():
        now = time.perf_counter()
        controller.update(now)

        try:
            raw = capture.grab()
        except Exception as exc:
            raise RuntimeError(f"Screen capture failed: {exc}") from exc

        work_bgr = _to_work_frame(raw, work_size)
        hsv = cv2.cvtColor(work_bgr, cv2.COLOR_BGR2HSV)

        now = time.perf_counter()
        result = tracker.update(hsv)
        bot.step(result, now)

        if debug is not None:
            debug.show(work_bgr, result, bot.state.value)
            if debug.closed:
                return "debug window closed"

        if overlay is not None:
            overlay.show(result, bot.state.value)
            if overlay.closed:
                overlay = None

        controller.update(time.perf_counter())

        next_frame_at += period
        after = time.perf_counter()
        if after - next_frame_at > period:
            next_frame_at = after
        delay = next_frame_at - after
        if delay > 0.0:
            stop_event.wait(delay)

    return ""


def run_session(config_path: Path, debug_enabled: bool) -> int:
    cv2.setNumThreads(1)
    config = load_config(config_path)

    capture: Optional[ScreenCapture] = None
    controller: Optional[InputController] = None
    kill_switch: Optional[KillSwitch] = None
    debug: Optional[DebugPreview] = None
    overlay: Optional[GameOverlay] = None
    stop_event = threading.Event()

    try:
        capture = ScreenCapture(config.capture)
        detector = ReindeerDetector(config.detection)
        tracker = ReindeerTracker(
            detector,
            config.detection.roi_size_px,
            config.detection.lost_frames_before_full_scan,
            config.detection.confirm_frames,
            config.detection.confirm_radius_px,
        )

        LOG.info(
            "Capture: monitor %d, %dx%d at (%d,%d), scale %.2f -> %dx%d, cap %.1f FPS",
            config.capture.monitor,
            capture.width,
            capture.height,
            capture.bounds["left"],
            capture.bounds["top"],
            config.capture.scale,
            capture.work_size[0],
            capture.work_size[1],
            config.capture.fps_cap,
        )
        LOG.info(
            "Movement keys: %s/%s/%s/%s (up/left/down/right). Tame: %s.",
            config.input.up,
            config.input.left,
            config.input.down,
            config.input.right,
            _describe_tame_binding(config.input.tame),
        )

        controller = InputController(config.input)
        kill_switch = KillSwitch(stop_event, controller)

        if debug_enabled:
            debug = DebugPreview(config.detection, tracker.update_config)
            LOG.info("Debug preview is open. Sliders update the detector live.")

        # Start the F8 listener before the countdown so it works at any time.
        kill_switch.start()

        if config.overlay.enabled:
            try:
                overlay = GameOverlay(
                    capture.bounds,
                    config.capture.scale,
                    config.overlay.show_roi,
                    config.detection.lost_frames_before_full_scan,
                )
                LOG.info("Game overlay is on. Press F8 to stop.")
            except RuntimeError as exc:
                overlay = None
                LOG.warning("Game overlay is off: %s", exc)

        if not _wait_start_delay(stop_event, config.start_delay_seconds, overlay):
            LOG.info("Stopped: %s. No input was sent.", kill_switch.reason or "stop requested")
            return 0

        LOG.info("Watching for a wild reindeer. Press F8 to stop.")
        loop_reason = _run_loop(
            config, capture, tracker, controller, stop_event, debug, overlay
        )

        if loop_reason:
            LOG.info("Stopped: %s. All keys released.", loop_reason)
        elif kill_switch.reason:
            LOG.info("Stopped: %s. All keys released.", kill_switch.reason)
        else:
            LOG.info("Stopped. All keys released.")
        return 0
    finally:
        # Release input first, then close windows and capture handles.
        if controller is not None:
            controller.close()
        if kill_switch is not None:
            kill_switch.stop()
        if debug is not None:
            debug.close()
        if overlay is not None:
            overlay.close()
        if capture is not None:
            capture.close()


def _describe_tame_binding(binding: TameBinding) -> str:
    if binding.kind == "key":
        return f"key '{binding.key}'"
    if binding.click_x is None or binding.click_y is None:
        return f"mouse {binding.mouse_button} click at the current cursor position"
    return f"mouse {binding.mouse_button} click at ({binding.click_x}, {binding.click_y})"


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Low-CPU Taming.io wild reindeer tracker and auto-taming helper."
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Open a live preview window with HSV sliders for tuning thresholds.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "config.json",
        help="Path to config.json (default: config.json next to bot.py).",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    _enable_windows_dpi_awareness()
    try:
        return run_session(args.config, args.debug)
    except ConfigError as exc:
        LOG.error("Configuration error: %s", exc)
        return 2
    except KeyboardInterrupt:
        LOG.info("Stopped: Ctrl+C pressed. All keys released.")
        return 0
    except RuntimeError as exc:
        LOG.error("%s", exc)
        return 1
    except Exception:
        LOG.exception("Unexpected error. All keys were released.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
