"""Next Heatpump R290 — Homey-port (uitgebreide variant van Next_heatpump)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL, Platform
from homeassistant.core import HomeAssistant

from .const import (
    DOMAIN,
    DEFAULT_PORT,
    DEFAULT_SLAVE,
    DEFAULT_SCAN_INTERVAL,
    CONF_EXPERT_MODE,
    CONF_PARAM_INTERVAL,
    DEFAULT_PARAM_INTERVAL,
    CONF_EXT_POWER,
    CONF_EXT_ENERGY,
)
from .coordinator import NextCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SWITCH, Platform.SELECT, Platform.CLIMATE]

CONF_SLAVE = "slave"


def _opt(entry: ConfigEntry, key: str, default):
    """Optie uit het optiescherm, met terugval op de oorspronkelijke setup-data."""
    return entry.options.get(key, entry.data.get(key, default))


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = NextCoordinator(
        hass,
        host=entry.data[CONF_HOST],
        port=entry.data.get(CONF_PORT, DEFAULT_PORT),
        slave=entry.data.get(CONF_SLAVE, DEFAULT_SLAVE),
        scan_interval=_opt(entry, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        expert_mode=_opt(entry, CONF_EXPERT_MODE, False),
        param_interval=_opt(entry, CONF_PARAM_INTERVAL, DEFAULT_PARAM_INTERVAL),
        entry_id=entry.entry_id,
        ext_power_entity=entry.options.get(CONF_EXT_POWER),
        ext_energy_entity=entry.options.get(CONF_EXT_ENERGY),
    )
    await coordinator.energy.async_load()
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Opties gewijzigd → integratie herladen zodat de nieuwe waarden gelden
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.energy.async_save()
    return unloaded
