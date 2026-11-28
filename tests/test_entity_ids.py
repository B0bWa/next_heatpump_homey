from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from custom_components.next_heatpump_homey.const import DOMAIN


async def test_fix_ids(hass, fake_modbus):
    e = MockConfigEntry(domain=DOMAIN, data={"host": "1.2.3.4", "port": 502, "slave": 1, "scan_interval": 30})
    e.add_to_hass(hass)
    reg = er.async_get(hass)
    # Bestaande registratie zonder voorvoegsel, zoals bij de gebruiker
    reg.async_get_or_create("sensor", DOMAIN, f"{e.entry_id}_ctrl_health", suggested_object_id="health_status",
                            config_entry=e)
    assert reg.async_get("sensor.health_status") is not None
    await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert reg.async_get("sensor.health_status") is None
    ent = reg.async_get("sensor.next_homey_health_status")
    assert ent is not None and ent.device_id is not None
    assert hass.states.get("sensor.next_homey_health_status") is not None
