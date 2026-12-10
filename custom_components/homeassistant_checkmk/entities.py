"""Entity classes for Checkmk."""

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .utils import metric_device_class

SERVICE_STATE_MAP = {
    0: "OK",
    1: "WARN",
    2: "CRIT",
    3: "UNKNOWN",
}

HOST_STATE_MAP = {
    0: "UP",
    1: "DOWN",
    2: "UNREACH",
    3: "UNKNOWN",
}


def _map_state(state, state_map):
    if isinstance(state, str) and state.isdigit():
        state = int(state)
    if isinstance(state, int):
        return state_map.get(state, "UNKNOWN")
    return state if state is not None else "unknown"


def _host_device_info(host_name):
    # Keep the existing registry identifier shared by all sensors for the host.
    return {
        "identifiers": {(DOMAIN, host_name)},
        "manufacturer": "Checkmk",
        "name": f"Checkmk Host {host_name}",
        "model": "Checkmk Host",
    }


class CheckmkServiceSensor(CoordinatorEntity, SensorEntity):
    """Report the current monitoring state of one Checkmk service."""

    def __init__(self, coordinator, host_name, service_name):
        super().__init__(coordinator)
        self._host_name = host_name
        self._service_name = service_name
        self._attr_name = f"Checkmk {host_name} {service_name}"
        self._attr_unique_id = f"checkmk_{host_name}_{service_name}"
        self._attr_device_info = _host_device_info(host_name)

    @property
    def state(self):
        service = self.coordinator.data.get((self._host_name, self._service_name))
        return _map_state(service.get("state"), SERVICE_STATE_MAP) if service else None

    @property
    def available(self):
        return (
            super().available
            and (self._host_name, self._service_name) in self.coordinator.data
        )


class CheckmkMetricSensor(CoordinatorEntity, SensorEntity):
    """Numeric Home Assistant sensor backed by one Checkmk metric."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, host_name, service_name, metric):
        super().__init__(coordinator)
        self._host_name = host_name
        self._service_name = service_name
        self._metric_name = metric["name"]
        self._attr_name = f"Checkmk {host_name} {service_name} {self._metric_name}"
        self._attr_unique_id = f"checkmk_{host_name}_{service_name}_{self._metric_name}"
        self._attr_native_unit_of_measurement = metric["unit"]
        self._attr_device_class = metric_device_class(metric["unit"])
        self._attr_device_info = _host_device_info(host_name)

    @property
    def native_value(self):
        metric = self._current_metric()
        return metric["value"] if metric else None

    @property
    def available(self):
        return super().available and self._current_metric() is not None

    @property
    def extra_state_attributes(self):
        metric = self._current_metric()
        if metric is None:
            return None
        return {
            key: metric[key]
            for key in ("warning", "critical", "minimum", "maximum")
            if metric[key] is not None
        }

    def _current_metric(self):
        service = self.coordinator.data.get((self._host_name, self._service_name))
        if not service:
            return None
        return service["metrics"].get(self._metric_name)


class CheckmkHostSensor(CoordinatorEntity, SensorEntity):
    """Report one host state from the shared host refresh."""

    def __init__(self, coordinator, host_name: str):
        super().__init__(coordinator)
        self._host_name = host_name
        self._attr_name = f"Checkmk Host {host_name}"
        self._attr_unique_id = f"checkmk_{host_name}"
        self._attr_device_info = _host_device_info(host_name)

    @property
    def native_value(self):
        states = self.coordinator.data or {}
        return _map_state(states.get(self._host_name), HOST_STATE_MAP)

    @property
    def available(self):
        return super().available and self._host_name in (self.coordinator.data or {})
