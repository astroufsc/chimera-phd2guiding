# SPDX-FileCopyrightText: 2026-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chimera autoguider instrument backed by a local PHD2/OpenPHD2 instance.

PHD2 owns the guide camera and the mount connection; this instrument
drives it through the PHD2 event server (TCP, default port 4400) and
translates PHD2 events into chimera Autoguider events.
"""

import threading
import time
from typing import Any

from chimera.core.chimeraobject import ChimeraObject
from chimera.core.lock import lock
from chimera.interfaces.autoguider import (
    Autoguider,
    GuiderException,
    GuiderStatus,
    StarNotFoundException,
)

from chimera_phd2guiding.phd2_client import PHD2Client, PHD2Error

# PHD2 application state -> chimera GuiderStatus
STATE_MAP = {
    "Stopped": GuiderStatus.OFF,
    "Selected": GuiderStatus.OK,
    "Looping": GuiderStatus.OK,
    "Calibrating": GuiderStatus.CALIBRATING,
    "Guiding": GuiderStatus.GUIDING,
    "LostLock": GuiderStatus.ERROR,
    "Paused": GuiderStatus.PAUSED,
}


class PHD2Guiding(ChimeraObject, Autoguider):
    """Autoguider that delegates star acquisition, calibration and guide
    corrections to a running PHD2 instance."""

    __config__ = {
        "phd2_host": "127.0.0.1",  # Host where PHD2 is running.
        "phd2_port": 4400,  # PHD2 event server port (4400 + instance - 1).
        "rpc_timeout": 10.0,  # Timeout (s) for PHD2 JSON-RPC calls.
        "recalibrate": False,  # Always recalibrate when starting to guide.
        "exptime": None,  # Guide camera exposure time (s). None keeps the PHD2 setting.
    }

    def __init__(self) -> None:
        ChimeraObject.__init__(self)

        self._client: PHD2Client | None = None
        self._lock_position: list[float] | None = None
        self._last_dither_offset: list[float] | None = None
        self._aborting = False

        self._settle_done = threading.Event()
        self._settle_result: dict[str, Any] = {}
        self._settle_op: str | None = None

    def __start__(self) -> None:
        self._client = PHD2Client(
            host=self["phd2_host"],
            port=int(self["phd2_port"]),
            event_callback=self._on_phd2_event,
            timeout=float(self["rpc_timeout"]),
        )

        try:
            self._connect()
        except PHD2Error as e:
            self.log.warning(f"{e} Will keep retrying in the background.")

        # control() only retries the PHD2 connection, no need to hurry
        self.set_hz(0.1)

    def __stop__(self) -> None:
        if self._client is not None:
            self._client.disconnect()

    def control(self) -> bool:
        assert self._client is not None
        if not self._client.is_connected():
            try:
                self._connect()
            except PHD2Error:
                pass
        return True

    # Autoguider interface

    @lock
    def start_guiding(self, recalibrate=False, wait=False):
        self._ensure_equipment_connected()

        if self["exptime"] is not None:
            self._call("set_exposure", [int(float(self["exptime"]) * 1000)])

        self._aborting = False
        self._begin_settle("guide")

        self.log.info("Asking PHD2 to start guiding.")
        self._call(
            "guide",
            {
                "settle": self._settle_params(),
                "recalibrate": bool(recalibrate or self["recalibrate"]),
            },
        )

        if wait:
            result = self._wait_settle()
            if result.get("Status", 0) != 0:
                raise GuiderException(
                    f"Guider failed to settle: {result.get('Error', 'unknown error')}"
                )

    def stop_guiding(self):
        self.log.info("Asking PHD2 to stop guiding.")
        self._call("stop_capture")

    def abort(self):
        self._aborting = True
        try:
            self._call("stop_capture")
        except PHD2Error as e:
            self._aborting = False
            raise GuiderException(f"Could not abort guiding: {e}") from e

    def is_guiding(self):
        return self._app_state() in ("Guiding", "LostLock")

    def get_status(self):
        if self._client is None or not self._client.is_connected():
            return GuiderStatus.ERROR
        return STATE_MAP.get(self._app_state(), GuiderStatus.ERROR)

    @lock
    def dither(self, amount=None, ra_only=None, wait=False):
        if not self.is_guiding():
            raise GuiderException("Cannot dither: not guiding.")

        amount = float(self["dither_amount"] if amount is None else amount)
        ra_only = bool(self["dither_ra_only"] if ra_only is None else ra_only)

        self._begin_settle("dither")

        self.log.info(f"Dithering by up to {amount} pixels (ra_only={ra_only}).")
        self._call(
            "dither",
            {"amount": amount, "raOnly": ra_only, "settle": self._settle_params()},
        )

        if wait:
            result = self._wait_settle()
            if result.get("Status", 0) != 0:
                raise GuiderException(
                    f"Dither failed to settle: {result.get('Error', 'unknown error')}"
                )

    @lock
    def find_star(self):
        self._ensure_equipment_connected()

        # find_star needs star images: start looping exposures if idle
        if self._app_state() == "Stopped":
            self.log.info("Starting PHD2 looping exposures to look for a star.")
            self._call("loop")
            exptime_ms = self._call("get_exposure")
            time.sleep(2 * exptime_ms / 1000.0 + 1.0)

        tries = 0
        while True:
            tries += 1
            try:
                position = self._call("find_star")
                self.log.info(f"Guide star found at {position}.")
                return position
            except PHD2Error as e:
                if tries >= int(self["max_acquire_tries"]):
                    raise StarNotFoundException(
                        f"PHD2 could not find a guide star: {e}"
                    ) from e
                time.sleep(1.0)

    # internals

    def _connect(self) -> None:
        assert self._client is not None
        self._client.connect()
        self.log.info(f"Connected to PHD2 at {self['phd2_host']}:{self['phd2_port']}.")

    def _call(self, method: str, params: Any = None) -> Any:
        assert self._client is not None
        try:
            return self._client.call(method, params)
        except PHD2Error as e:
            raise GuiderException(f"PHD2 '{method}' failed: {e}") from e

    def _app_state(self) -> str:
        return self._call("get_app_state")

    def _ensure_equipment_connected(self) -> None:
        if self._client is not None and not self._client.is_connected():
            self._connect()
        if not self._call("get_connected"):
            self.log.info("Connecting PHD2 equipment (camera/mount).")
            self._call("set_connected", [True])

    def _settle_params(self) -> dict[str, float]:
        return {
            "pixels": float(self["settle_pixels"]),
            "time": float(self["settle_time"]),
            "timeout": float(self["settle_timeout"]),
        }

    def _begin_settle(self, op: str) -> None:
        self._settle_op = op
        self._settle_result = {}
        self._settle_done.clear()

    def _wait_settle(self) -> dict[str, Any]:
        # settling only starts after acquisition (and maybe calibration),
        # so allow a generous margin on top of the settle timeout
        timeout = float(self["settle_timeout"]) + 300.0
        if not self._settle_done.wait(timeout):
            raise GuiderException(f"Guider did not settle after {timeout} s.")
        return self._settle_result

    def _on_phd2_event(self, name: str, payload: dict[str, Any]) -> None:
        if name == "__disconnected__":
            self.log.warning("Lost connection to PHD2.")
            return

        if name == "StarSelected":
            self._lock_position = [payload.get("X"), payload.get("Y")]
            self.star_acquired(self._lock_position)

        elif name == "StarLost":
            self.log.warning("PHD2 lost the guide star.")
            self.star_lost()

        elif name == "LockPositionSet":
            self._lock_position = [payload.get("X"), payload.get("Y")]

        elif name == "StartGuiding":
            self.log.info(f"PHD2 started guiding at {self._lock_position}.")
            self.guide_start(self._lock_position)

        elif name == "GuidingStopped":
            status = GuiderStatus.ABORTED if self._aborting else GuiderStatus.OFF
            self._aborting = False
            self.log.info(f"PHD2 stopped guiding ({status}).")
            self.guide_stop(status)

        elif name == "GuideStep":
            self.offset_complete(
                {
                    "frame": payload.get("Frame"),
                    "dx": payload.get("dx"),
                    "dy": payload.get("dy"),
                    "ra_distance": payload.get("RADistanceRaw"),
                    "dec_distance": payload.get("DECDistanceRaw"),
                    "snr": payload.get("SNR"),
                }
            )

        elif name == "GuidingDithered":
            self._last_dither_offset = [payload.get("dx"), payload.get("dy")]

        elif name == "SettleDone":
            self._settle_result = payload
            self._settle_done.set()
            if self._settle_op == "dither":
                status = (
                    GuiderStatus.OK
                    if payload.get("Status") == 0
                    else GuiderStatus.ERROR
                )
                self.dither_complete(self._last_dither_offset, status)
            self._settle_op = None

        elif name == "Alert":
            self.log.warning(
                f"PHD2 alert ({payload.get('Type')}): {payload.get('Msg')}"
            )

        elif name == "Version":
            self.log.info(
                f"PHD2 version {payload.get('PHDVersion')} "
                f"(API {payload.get('OverlapSupport', '')})".strip()
            )
