"""Opnieuw configureren: ander IP-adres, instellingen blijven behouden."""
from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey.const import DOMAIN

from .test_phase_guard import realistic


async def test_reconfigure_keeps_settings(hass, fake_modbus):
    realistic(fake_modbus)
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "192.0.2.10", "port": 502, "slave": 1,
                                                 "scan_interval": 30}, options={"expert_mode": True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN][entry.entry_id].controls.settings.set("curve_supply_at_minus10", 47)

    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.0.2.20", "port": 502, "slave": 1})
    await hass.async_block_till_done()
    assert result["type"] == "abort" and result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "192.0.2.20" and entry.data["scan_interval"] == 30
    assert entry.options == {"expert_mode": True}
    assert "192.0.2.20" in entry.title
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.controls.settings.get("curve_supply_at_minus10") == 47
