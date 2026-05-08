from __future__ import annotations

from typing import TypeAlias
from homeassistant.components.device_tracker.config_entry import ScannerEntity
from homeassistant.components.device_tracker.const import SourceType
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .coordinator import TPLinkRouterCoordinator
from .const import (
    DOMAIN,
    EVENT_NEW_DEVICE,
    EVENT_ONLINE,
    EVENT_OFFLINE,
)
from tplinkrouterc6u import Device

MAC_ADDR: TypeAlias = str


async def async_setup_entry(
        hass: HomeAssistant,
        entry: ConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    tracked: dict[MAC_ADDR, TPLinkTracker] = {}
    tracked_decos: dict[MAC_ADDR, TPLinkDecoNodeTracker] = {}

    @callback
    def coordinator_updated():
        """Update the status of the device."""
        update_items(coordinator, async_add_entities, tracked)
        if coordinator.is_deco:
            update_deco_nodes(coordinator, async_add_entities, tracked_decos)

    entry.async_on_unload(coordinator.async_add_listener(coordinator_updated))
    coordinator_updated()


def _deco_name(deco) -> str:
    return deco.custom_nickname or deco.nickname or deco.macaddr


@callback
def update_deco_nodes(
        coordinator: TPLinkRouterCoordinator,
        async_add_entities: AddEntitiesCallback,
        tracked_decos: dict[MAC_ADDR, TPLinkDecoNodeTracker],
) -> None:
    new: list[TPLinkDecoNodeTracker] = []
    for deco in coordinator.decos:
        if deco.macaddr in tracked_decos:
            tracked_decos[deco.macaddr].deco = deco
        else:
            ent = TPLinkDecoNodeTracker(coordinator, deco)
            tracked_decos[deco.macaddr] = ent
            new.append(ent)
    if new:
        async_add_entities(new)


@callback
def update_items(
        coordinator: TPLinkRouterCoordinator,
        async_add_entities: AddEntitiesCallback,
        tracked: dict[MAC_ADDR, TPLinkTracker],
) -> None:
    """Update tracked device state from the hub."""
    new_tracked: list[TPLinkTracker] = []
    active: list[MAC_ADDR] = []
    fire_event = tracked != {}
    # On Deco, prefer the per-node-attributed client list (carries deco_mac,
    # wire_type, interface). Fall back to status.devices for everything else.
    devices = coordinator.deco_clients if coordinator.is_deco and coordinator.deco_clients \
        else coordinator.status.devices
    for device in devices:
        active.append(device.macaddr)
        if device.macaddr not in tracked:
            tracked[device.macaddr] = TPLinkTracker(coordinator, device)
            new_tracked.append(tracked[device.macaddr])
            if fire_event:
                coordinator.hass.bus.fire(EVENT_NEW_DEVICE, tracked[device.macaddr].data)
        else:
            tracked[device.macaddr].device = device
            if fire_event and not tracked[device.macaddr].active and device.active:
                coordinator.hass.bus.fire(EVENT_ONLINE, tracked[device.macaddr].data)
            if fire_event and tracked[device.macaddr].active and not device.active:
                coordinator.hass.bus.fire(EVENT_OFFLINE, tracked[device.macaddr].data)
        tracked[device.macaddr].active = device.active

    if new_tracked:
        async_add_entities(new_tracked)

    for mac in tracked:
        if mac not in active and tracked[mac].active:
            tracked[mac].active = False
            coordinator.hass.bus.fire(EVENT_OFFLINE, tracked[mac].data)


class TPLinkTracker(CoordinatorEntity, ScannerEntity):
    """Representation of network device."""

    def __init__(
            self,
            coordinator: TPLinkRouterCoordinator,
            data: Device,
    ) -> None:
        """Initialize the tracked device."""
        self.device = data
        self.active = True

        super().__init__(coordinator)

    @property
    def is_connected(self) -> bool:
        """Return true if the client is connected to the network."""
        return self.active

    @property
    def source_type(self) -> str:
        """Return the source type of the client."""
        return SourceType.ROUTER

    @property
    def name(self) -> str:
        """Return the name of the client."""
        return self.device.hostname if self.device.hostname != '' else self.device.macaddr

    @property
    def hostname(self) -> str:
        """Return the hostname of the client."""
        return self.device.hostname

    @property
    def mac_address(self) -> MAC_ADDR:
        """Return the mac address of the client."""
        return self.device.macaddr

    @property
    def ip_address(self) -> str:
        """Return the ip address of the client."""
        return self.device.ipaddr

    @property
    def unique_id(self) -> str:
        """Return an unique identifier for this device."""
        return f"{self.coordinator.unique_id}_{DOMAIN}_{self.mac_address}"

    @property
    def icon(self) -> str:
        """Return device icon."""
        return "mdi:lan-connect" if self.is_connected else "mdi:lan-disconnect"

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        attributes = {
            'connection': self.device.type.get_type(),
            'band': self.device.type.get_band(),
            'packets_sent': self.device.packets_sent,
            'packets_received': self.device.packets_received
        }
        if self.device.down_speed is not None or self.device.up_speed is not None:
            attributes['up_speed'] = self.device.up_speed
            attributes['down_speed'] = self.device.down_speed
        if self.device.tx_rate is not None or self.device.rx_rate is not None:
            attributes['tx_rate'] = self.device.tx_rate
            attributes['rx_rate'] = self.device.rx_rate
        if self.device.online_time is not None:
            attributes['online_time'] = self.device.online_time
        if self.device.traffic_usage is not None:
            attributes['traffic_usage'] = self.device.traffic_usage
        if self.device.signal is not None:
            attributes['signal'] = self.device.signal
        # Deco-specific attribution (None on non-Deco routers).
        deco_mac = getattr(self.device, 'deco_mac', None)
        if deco_mac is not None:
            attributes['connected_to_deco'] = deco_mac
            attributes['connected_to_deco_name'] = self._deco_friendly_name(deco_mac)
        wire_type = getattr(self.device, 'wire_type', None)
        if wire_type is not None:
            attributes['wire_type'] = wire_type
        interface = getattr(self.device, 'interface', None)
        if interface is not None:
            attributes['interface'] = interface
        return attributes

    def _deco_friendly_name(self, deco_mac: str) -> str:
        for d in self.coordinator.decos:
            if d.macaddr == deco_mac:
                return _deco_name(d)
        return deco_mac

    @property
    def data(self) -> dict[str, str]:
        return dict(self.extra_state_attributes.items() | {
            'hostname': self.hostname,
            'ip_address': self.ip_address,
            'mac_address': self.mac_address,
        }.items())

    @property
    def entity_registry_enabled_default(self) -> bool:
        return True


class TPLinkDecoNodeTracker(CoordinatorEntity, ScannerEntity):
    """One entity per Deco node in the mesh — tracks online/offline state."""

    def __init__(self, coordinator: TPLinkRouterCoordinator, deco) -> None:
        self.deco = deco
        super().__init__(coordinator)

    @property
    def is_connected(self) -> bool:
        return self.deco.is_online

    @property
    def source_type(self) -> str:
        return SourceType.ROUTER

    @property
    def name(self) -> str:
        return f"Deco {_deco_name(self.deco)}"

    @property
    def hostname(self) -> str:
        return _deco_name(self.deco)

    @property
    def mac_address(self) -> MAC_ADDR:
        return self.deco.macaddr

    @property
    def ip_address(self) -> str | None:
        return self.deco.ipaddr

    @property
    def unique_id(self) -> str:
        return f"{self.coordinator.unique_id}_{DOMAIN}_deco_{self.deco.macaddr}"

    @property
    def icon(self) -> str:
        return "mdi:router-wireless" if self.is_connected else "mdi:router-wireless-off"

    @property
    def client_count(self) -> int:
        return sum(1 for c in self.coordinator.deco_clients
                   if getattr(c, 'deco_mac', None) == self.deco.macaddr)

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {
            'client_count': self.client_count,
            'role': self.deco.role,
            'model': self.deco.model,
            'hardware_version': self.deco.hardware_ver,
            'software_version': self.deco.software_ver,
            'group_status': self.deco.group_status,
            'inet_status': self.deco.inet_status,
            'inet_error_msg': self.deco.inet_error_msg,
            'signal_2g': self.deco.signal_2g,
            'signal_5g': self.deco.signal_5g,
            'signal_6g': self.deco.signal_6g,
            'connection_type': self.deco.connection_type,
            'backhaul_speed': self.deco.backhaul_speed,
            'parent_device_id': self.deco.parent_device_id,
        }

    @property
    def entity_registry_enabled_default(self) -> bool:
        return True
