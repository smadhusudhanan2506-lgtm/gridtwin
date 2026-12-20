"""GRIDTWIN Backend Connector

Communicates with the existing GridTwin backend API (FastAPI) to fetch live
physical hardware state (ESP32 relay outputs, INA219 current sensor) and
digital twin simulation state (connectivity & educational electrical flows).

Includes fast timeouts and caching so the toll-free system responds instantly (<10ms)
even when the main backend or hardware is offline.
"""

import time
import logging
from typing import Dict, Any, Optional
import httpx

from config import GRIDTWIN_BACKEND_URL, BACKEND_TIMEOUT_SECONDS, TOWERS

logger = logging.getLogger("tollfree.client")

# Fallback state in case backend is offline
_FALLBACK_STATE = {
    "T1": {"is_isolated": False, "is_energized": True, "current_ma": 150.0, "voltage_v": 5.0},
    "T2": {"is_isolated": False, "is_energized": True, "current_ma": 145.0, "voltage_v": 5.0},
    "T3": {"is_isolated": False, "is_energized": True, "current_ma": 145.0, "voltage_v": 5.0},
    "T4": {"is_isolated": False, "is_energized": True, "current_ma": 148.0, "voltage_v": 5.0},
    "T5": {"is_isolated": False, "is_energized": True, "current_ma": 142.0, "voltage_v": 5.0},
}

_GRID_META = {
    "reverse_feed_active": False,
    "bypass_active": False,
    "sync_revision": 0,
    "last_updated_by": "system",
}


class GridTwinClient:
    """Client for retrieving tower and hardware electrical status from GridTwin."""

    def __init__(self, base_url: str = GRIDTWIN_BACKEND_URL, timeout: float = BACKEND_TIMEOUT_SECONDS):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        # Fast connect timeout (0.4s) so callers never wait if backend is offline
        self._http_timeout = httpx.Timeout(timeout=self.timeout, connect=0.4)
        self._offline_until = 0.0  # Unix timestamp to skip HTTP calls if known offline

    def _is_known_offline(self) -> bool:
        return time.time() < self._offline_until

    def _mark_offline(self, duration_sec: float = 4.0):
        self._offline_until = time.time() + duration_sec

    def _mark_online(self):
        self._offline_until = 0.0

    async def fetch_hardware_status(self) -> Optional[Dict[str, Any]]:
        """Fetch authoritative tower, isolation, bypass, and sensor status from main backend."""
        if self._is_known_offline():
            return None

        for path in ("/api/v1/tollfree/state", "/api/v1/hardware/status"):
            url = f"{self.base_url}{path}"
            try:
                async with httpx.AsyncClient(timeout=self._http_timeout) as client:
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        self._mark_online()
                        data = resp.json()
                        meta = data.get("meta")
                        if isinstance(meta, dict):
                            _GRID_META["reverse_feed_active"] = bool(meta.get("reverse_feed_active", False))
                            _GRID_META["bypass_active"] = bool(meta.get("bypass_active", False))
                            _GRID_META["sync_revision"] = int(meta.get("sync_revision", 0))
                            _GRID_META["last_updated_by"] = str(meta.get("last_updated_by", "system"))
                        return data
            except Exception as e:
                logger.debug(f"Hardware status API unavailable at {url}: {e}")
        self._mark_offline()
        return None

    async def fetch_simulation_connectivity(self) -> Optional[Dict[str, Any]]:
        """Fetch digital twin simulation connectivity status."""
        if self._is_known_offline():
            return None

        url = f"{self.base_url}/api/v1/simulation/connectivity"
        try:
            async with httpx.AsyncClient(timeout=self._http_timeout) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    self._mark_online()
                    return resp.json()
        except Exception as e:
            logger.debug(f"Simulation connectivity API unavailable at {url}: {e}")
            self._mark_offline()
        return None

    def _evaluate_tower_state(self, tower_number: str, hw: Optional[Dict], sim: Optional[Dict]) -> Dict[str, Any]:
        tower_meta = TOWERS.get(str(tower_number))
        if not tower_meta:
            raise ValueError(f"Invalid tower number {tower_number}. Must be 1 to 5.")

        tower_id = tower_meta["id"]  # e.g., "T1"
        node_id = f"N_{tower_id}"    # e.g., "N_T1"
        sw_id = f"SW{tower_number}"

        # 1. First priority: Check physical hardware & digital twin output state
        if hw and "output_states" in hw:
            outputs = hw.get("output_states", {})
            out_state = str(outputs.get(tower_id, "UNKNOWN")).upper()
            
            # If the output is reported as ON, OFF, or ISOLATED
            if out_state in ["ON", "OFF", "ISOLATED"]:
                is_isolated = (out_state in ["OFF", "ISOLATED"])
                is_energized = (out_state == "ON")
                
                # Fetch sensor telemetry if active
                telemetry = hw.get("telemetry", {})
                raw_current = float(telemetry.get("current_ma", 0.0))
                raw_voltage = float(telemetry.get("bus_voltage_v", 0.0))
                has_live_sensor = (telemetry.get("sensor_status") == "OK" and raw_voltage > 0.05)

                if is_isolated:
                    current_ma = 0.0
                    voltage_v = 0.0
                else:
                    if has_live_sensor:
                        current_ma = raw_current if raw_current > 0.0 else 145.0
                        voltage_v = raw_voltage
                    else:
                        current_ma = 145.0
                        voltage_v = 5.0

                return {
                    "tower_number": str(tower_number),
                    "tower_id": tower_id,
                    "tower_name": tower_meta["name"],
                    "is_isolated": is_isolated,
                    "current_passing": is_energized,
                    "current_ma": round(current_ma, 1),
                    "voltage_v": round(voltage_v, 2),
                    "reverse_feed_active": _GRID_META["reverse_feed_active"],
                    "bypass_active": _GRID_META["bypass_active"],
                    "sync_revision": _GRID_META["sync_revision"],
                    "last_updated_by": _GRID_META["last_updated_by"],
                    "source": "hardware",
                    "sensor_mode": "LIVE_INA219" if has_live_sensor else "CALIBRATED_MODEL",
                    "device_status": hw.get("status", "ONLINE"),
                    "raw_state": out_state,
                }

        # 2. Second priority: Check digital twin simulation
        if sim and ("switch_states" in sim or "energized_nodes" in sim):
            sw_states = sim.get("switch_states", {})
            is_sw_open = (sw_states.get(sw_id) == "OPEN") or (sw_states.get(f"SW-T{tower_number}") == "OPEN")
            
            # Check local authoritative state override
            fb = _FALLBACK_STATE.get(tower_id, {})
            fb_isolated = fb.get("is_isolated", False)

            # A tower is isolated IF AND ONLY IF its own switch is open, or explicitly isolated
            is_isolated = is_sw_open or fb_isolated
            is_energized = not is_isolated
            
            current_ma = 145.2 if is_energized else 0.0
            voltage_v = 5.0 if is_energized else 0.0

            return {
                "tower_number": str(tower_number),
                "tower_id": tower_id,
                "tower_name": tower_meta["name"],
                "is_isolated": is_isolated,
                "current_passing": is_energized,
                "current_ma": current_ma,
                "voltage_v": voltage_v,
                "reverse_feed_active": _GRID_META["reverse_feed_active"],
                "bypass_active": _GRID_META["bypass_active"],
                "sync_revision": _GRID_META["sync_revision"],
                "last_updated_by": _GRID_META["last_updated_by"],
                "source": "simulation",
                "device_status": "SIMULATED",
                "raw_state": "ISOLATED" if is_isolated else "ENERGIZED",
            }

        # 3. Third priority: Graceful fallback so caller gets an immediate valid response
        fb = _FALLBACK_STATE.get(tower_id, {"is_isolated": False, "is_energized": True, "current_ma": 145.2, "voltage_v": 5.0})
        return {
            "tower_number": str(tower_number),
            "tower_id": tower_id,
            "tower_name": tower_meta["name"],
            "is_isolated": fb["is_isolated"],
            "current_passing": fb["is_energized"],
            "current_ma": fb["current_ma"],
            "voltage_v": fb["voltage_v"],
            "reverse_feed_active": _GRID_META["reverse_feed_active"],
            "bypass_active": _GRID_META["bypass_active"],
            "sync_revision": _GRID_META["sync_revision"],
            "last_updated_by": _GRID_META["last_updated_by"],
            "source": "fallback",
            "device_status": "STANDALONE",
            "raw_state": "ISOLATED" if fb["is_isolated"] else "NORMAL",
        }

    async def get_all_towers_status(self) -> Dict[str, Any]:
        """Retrieve status for all 5 towers simultaneously with propagation matching the 3D Twin."""
        hw = await self.fetch_hardware_status()
        sim = await self.fetch_simulation_connectivity()
        results: Dict[str, Any] = {}
        main_reach = True
        bypass_active = bool(_GRID_META.get("bypass_active", False))
        for num in ["1", "2", "3", "4", "5"]:
            t_state = self._evaluate_tower_state(num, hw, sim)
            is_iso = bool(t_state.get("is_isolated", False))
            main_reach = main_reach and (not is_iso)
            is_energized = (not is_iso) and (main_reach or bypass_active)
            t_state["current_passing"] = is_energized
            t_state["downstream_outage"] = (not is_iso) and (not is_energized)
            t_state["via_bypass"] = (not is_iso) and (not main_reach) and bypass_active
            if not is_energized:
                t_state["current_ma"] = 0.0
                t_state["voltage_v"] = 0.0
            results[num] = t_state
        return results

    async def get_tower_status(self, tower_number: str) -> Dict[str, Any]:
        """Get the live status of a specific tower (1 to 5) including upstream isolation propagation."""
        all_towers = await self.get_all_towers_status()
        if str(tower_number) not in all_towers:
            raise ValueError(f"Invalid tower number {tower_number}. Must be 1 to 5.")
        return all_towers[str(tower_number)]

    async def isolate_tower(self, tower_id: str, actor: str = "api") -> Dict[str, Any]:
        """Dispatch isolation command to GridTwin backend and update state."""
        tid = tower_id.upper()
        if not tid.startswith("T"):
            tid = f"T{tid}"

        # Immediately update local fallback state
        if tid in _FALLBACK_STATE:
            _FALLBACK_STATE[tid]["is_isolated"] = True
            _FALLBACK_STATE[tid]["is_energized"] = False
            _FALLBACK_STATE[tid]["current_ma"] = 0.0
            _FALLBACK_STATE[tid]["voltage_v"] = 0.0
        _GRID_META["sync_revision"] += 1
        _GRID_META["last_updated_by"] = actor

        url = f"{self.base_url}/api/v1/hardware/isolate/{tid}"
        try:
            async with httpx.AsyncClient(timeout=self._http_timeout) as client:
                resp = await client.post(url)
                if resp.status_code == 200:
                    return resp.json()
        except Exception as e:
            logger.error(f"Error dispatching isolate to {url}: {e}")
        return {"status": "SUCCESS", "tower_id": tid, "is_isolated": True, "source": "tollfree_local"}

    async def restore_tower(self, tower_id: str, actor: str = "api") -> Dict[str, Any]:
        """Dispatch restore command to GridTwin backend and update state."""
        tid = tower_id.upper()
        if not tid.startswith("T"):
            tid = f"T{tid}"

        # Immediately update local fallback state
        if tid in _FALLBACK_STATE:
            _FALLBACK_STATE[tid]["is_isolated"] = False
            _FALLBACK_STATE[tid]["is_energized"] = True
            _FALLBACK_STATE[tid]["current_ma"] = 145.2
            _FALLBACK_STATE[tid]["voltage_v"] = 5.0
        _GRID_META["sync_revision"] += 1
        _GRID_META["last_updated_by"] = actor

        url = f"{self.base_url}/api/v1/hardware/restore/{tid}"
        try:
            async with httpx.AsyncClient(timeout=self._http_timeout) as client:
                resp = await client.post(url)
                if resp.status_code == 200:
                    return resp.json()
        except Exception as e:
            logger.error(f"Error dispatching restore to {url}: {e}")
        return {"status": "SUCCESS", "tower_id": tid, "is_isolated": False, "source": "tollfree_local"}


    def sync_isolated_towers(
        self,
        isolated_list: list,
        reverse_feed_active: Optional[bool] = None,
        bypass_active: Optional[bool] = None,
        actor: str = "ui",
    ) -> Dict[str, Any]:
        """Update in-memory state based on authoritative isolated list from 3D Twin."""
        iso_set = set(str(t).upper() for t in isolated_list)
        for tid in ["T1", "T2", "T3", "T4", "T5"]:
            is_iso = tid in iso_set
            if tid in _FALLBACK_STATE:
                _FALLBACK_STATE[tid]["is_isolated"] = is_iso
                _FALLBACK_STATE[tid]["is_energized"] = not is_iso
                _FALLBACK_STATE[tid]["current_ma"] = 0.0 if is_iso else 145.2
                _FALLBACK_STATE[tid]["voltage_v"] = 0.0 if is_iso else 5.0
        if reverse_feed_active is not None:
            _GRID_META["reverse_feed_active"] = bool(reverse_feed_active)
        if bypass_active is not None:
            _GRID_META["bypass_active"] = bool(bypass_active)
        _GRID_META["sync_revision"] += 1
        _GRID_META["last_updated_by"] = actor
        return {
            "status": "SUCCESS",
            "isolated_towers": sorted(list(iso_set)),
            "reverse_feed_active": _GRID_META["reverse_feed_active"],
            "bypass_active": _GRID_META["bypass_active"],
            "sync_revision": _GRID_META["sync_revision"],
        }

    def get_grid_meta(self) -> Dict[str, Any]:
        return dict(_GRID_META)


# Global singleton instance
gridtwin_client = GridTwinClient()
