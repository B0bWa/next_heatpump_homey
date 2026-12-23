"""Next Heatpump R290 — Homey-port (uitgebreide variant van Next_heatpump)."""
from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL, Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
import voluptuous as vol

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
    CONF_WEATHER,
    CONF_ROOM,
    SCAN_DIR,
    CONF_PRICE,
    CONF_SOLAR,
    CONF_PHASE_CURRENT,
    CONF_LOAD_SWITCH,
    CONF_LOAD_POWER,
)
from .adaptive import Adaptive
from .learning import Learning
from .diagnostics_report import Diagnostics
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change
from .controls import Controls, Settings, compare_scans, latest_scans, save_scan, scan_registers
from .coordinator import NextCoordinator
from .tuya import (
    CONF_CONNECTION, CONNECTION_TUYA, CONF_DEVICE_ID, CONF_LOCAL_KEY, CONF_PROTOCOL, TuyaCoordinator,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SWITCH, Platform.SELECT, Platform.CLIMATE, Platform.TIME]

CONF_SLAVE = "slave"


def _opt(entry: ConfigEntry, key: str, default):
    """Optie uit het optiescherm, met terugval op de oorspronkelijke setup-data."""
    return entry.options.get(key, entry.data.get(key, default))


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.data.get(CONF_CONNECTION) == CONNECTION_TUYA:
        coordinator = TuyaCoordinator(
            hass,
            host=entry.data[CONF_HOST],
            device_id=entry.data[CONF_DEVICE_ID],
            local_key=entry.data[CONF_LOCAL_KEY],
            protocol=entry.data.get(CONF_PROTOCOL, "3.4"),
            scan_interval=_opt(entry, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            entry_id=entry.entry_id,
            ext_power_entity=entry.options.get(CONF_EXT_POWER),
            ext_energy_entity=entry.options.get(CONF_EXT_ENERGY),
        )
    else:
        coordinator = _modbus_coordinator(hass, entry)
    await _async_finish_setup(hass, entry, coordinator)
    await _async_register_frontend(hass)
    return True


def _modbus_coordinator(hass: HomeAssistant, entry: ConfigEntry) -> NextCoordinator:
    return NextCoordinator(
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


SCHEMA_JS_URL = "/next_heatpump_homey/next-homey-schema.js"


async def _async_register_frontend(hass: HomeAssistant) -> None:
    """Kaart custom:next-homey-schema-card beschikbaar maken (eenmalig)."""
    if hass.data.get(f"{DOMAIN}_frontend") or getattr(hass, "http", None) is None:
        return
    hass.data[f"{DOMAIN}_frontend"] = True
    try:
        from homeassistant.components.frontend import add_extra_js_url  # noqa: PLC0415
        from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415
        path = Path(__file__).parent / "frontend" / "next-homey-schema.js"
        await hass.http.async_register_static_paths([StaticPathConfig(SCHEMA_JS_URL, str(path), False)])
        from homeassistant.loader import async_get_integration  # noqa: PLC0415
        version = (await async_get_integration(hass, DOMAIN)).version   # al ingelezen, geen bestandstoegang
        add_extra_js_url(hass, f"{SCHEMA_JS_URL}?v={version}")
    except Exception as err:  # noqa: BLE001 — kaart is extra; integratie werkt ook zonder
        _LOGGER.warning("Kaart voor het processchema niet geregistreerd: %s", err)


async def _async_finish_setup(hass: HomeAssistant, entry: ConfigEntry, coordinator) -> None:
    await coordinator.energy.async_load()
    settings = Settings(hass, entry.entry_id)
    await settings.async_load()
    coordinator.controls = Controls(hass, coordinator, settings)
    coordinator.controls.weather_entity = entry.options.get(CONF_WEATHER)
    coordinator.controls.room_entity = entry.options.get(CONF_ROOM)
    coordinator.controls.phase_entity = entry.options.get(CONF_PHASE_CURRENT)
    coordinator.controls.load_entity = entry.options.get(CONF_LOAD_SWITCH)
    coordinator.controls.load_power_entity = entry.options.get(CONF_LOAD_POWER)
    adaptive = Adaptive(hass, coordinator.controls, entry.entry_id)
    await adaptive.async_load()
    adaptive.price_entity = entry.options.get(CONF_PRICE)
    adaptive.solar_entity = entry.options.get(CONF_SOLAR)
    coordinator.controls.adaptive = adaptive
    learning = Learning(hass, coordinator.controls, entry.entry_id)
    await learning.async_load()
    coordinator.controls.learning = learning
    diagnostics = Diagnostics(hass, coordinator, entry.entry_id)
    await diagnostics.async_load()
    coordinator.diagnostics = diagnostics
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _fix_entity_ids(hass, entry)
    # Opties gewijzigd → integratie herladen zodat de nieuwe waarden gelden
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    async def _weekly_report(now) -> None:
        if now.weekday() == 0 and coordinator.controls.settings.get("report_enabled"):
            try:
                await diagnostics.async_generate()
                coordinator.async_update_listeners()
            except Exception:  # rapport mag nooit de integratie breken
                import logging
                logging.getLogger(__name__).exception("Weekrapport maken mislukt")

    entry.async_on_unload(async_track_time_change(hass, _weekly_report, hour=8, minute=5, second=0))
    _setup_load_shedding(hass, entry, coordinator)
    _register_services(hass)
    return True


def _setup_load_shedding(hass: HomeAssistant, entry: ConfigEntry, coordinator) -> None:
    """Lastafschakeling direct laten reageren op een nieuwe fasestroom, niet pas bij de volgende poll."""
    controls = coordinator.controls
    if not controls.load_entity:
        return
    watched = [e for e in (controls.phase_entity, controls.load_power_entity) if e]

    async def _changed(event) -> None:
        await controls.async_evaluate_load()
        coordinator.async_update_listeners()

    async def _load_changed(event) -> None:
        new = event.data.get("new_state")
        controls.load_switched_externally(new.state if new else None)
        await _changed(event)

    if watched:
        entry.async_on_unload(async_track_state_change_event(hass, watched, _changed))
    entry.async_on_unload(async_track_state_change_event(hass, [controls.load_entity], _load_changed))


def _coordinators(hass: HomeAssistant) -> list[NextCoordinator]:
    return list(hass.data.get(DOMAIN, {}).values())


def _register_services(hass: HomeAssistant) -> None:
    """Registerscan en vergelijken (Homey-port fase 3)."""
    if hass.services.has_service(DOMAIN, "reset_energy"):
        return
    scan_dir = hass.config.path(SCAN_DIR)

    async def _scan(call: ServiceCall):
        coordinators = _coordinators(hass)
        if not coordinators:
            raise HomeAssistantError("Integratie niet geladen")
        coordinator = coordinators[0]
        if getattr(coordinator, "transport", "modbus") != "modbus":
            raise HomeAssistantError("Een registerscan kan alleen via een Modbus-verbinding")
        if not coordinator.last_update_success:
            raise HomeAssistantError("Warmtepomp niet verbonden (staat de schakelaar op TFT?)")
        registers = await hass.async_add_executor_job(scan_registers, coordinator)
        path = await hass.async_add_executor_job(
            save_scan, scan_dir, call.data.get("name", "scan"), registers
        )
        readable = sum(1 for v in registers.values() if v is not None)
        return {"file": path, "registers_read": readable}

    async def _compare(call: ServiceCall):
        a, b = call.data.get("file_a"), call.data.get("file_b")
        if not (a and b):
            files = await hass.async_add_executor_job(latest_scans, scan_dir, 2)
            if len(files) < 2:
                raise HomeAssistantError("Er zijn nog geen twee scans om te vergelijken")
            a, b = files
        diffs = await hass.async_add_executor_job(compare_scans, a, b)
        lines = [
            f"- **{d['register']}** {d['known_as'] or '(onbekend register)'}: {d['before']} → {d['after']}"
            for d in diffs
        ] or ["Geen verschillen."]
        persistent_notification.async_create(
            hass, "\n".join(lines),
            title="Next Homey – registerverschillen", notification_id="next_homey_scan_diff",
        )
        return {"file_a": a, "file_b": b, "differences": diffs}

    async def _reset_model(call: ServiceCall):
        for coordinator in _coordinators(hass):
            coordinator.controls.adaptive.reset_model()

    hass.services.async_register(DOMAIN, "reset_building_model", _reset_model)

    async def _reset_learning(call: ServiceCall):
        for coordinator in _coordinators(hass):
            if coordinator.controls.learning is not None:
                coordinator.controls.learning.reset()

    hass.services.async_register(DOMAIN, "reset_learning", _reset_learning)

    async def _reset_energy(call: ServiceCall):
        for coordinator in _coordinators(hass):
            coordinator.energy.reset()
            await coordinator.energy.async_save()
            await coordinator.async_request_refresh()

    hass.services.async_register(DOMAIN, "reset_energy", _reset_energy)

    async def _report(call: ServiceCall):
        coordinators = _coordinators(hass)
        if not coordinators:
            raise HomeAssistantError("Integratie niet geladen")
        coordinator = coordinators[0]
        report = await coordinator.diagnostics.async_generate(
            call.data.get("days"), call.data.get("notify", True)
        )
        coordinator.async_update_listeners()
        return {"file": report["file"], "markdown": report["markdown"]}

    hass.services.async_register(
        DOMAIN, "generate_report", _report,
        schema=vol.Schema({
            vol.Optional("days"): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=31)),
            vol.Optional("notify", default=True): bool,
        }),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "register_scan", _scan,
        schema=vol.Schema({vol.Optional("name", default="scan"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "compare_scans", _compare,
        schema=vol.Schema({vol.Optional("file_a"): str, vol.Optional("file_b"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.energy.async_save()
        if coordinator.controls:
            await coordinator.controls.settings.async_save()
        if coordinator.controls and coordinator.controls.adaptive:
            await coordinator.controls.adaptive.async_save()
        if coordinator.controls and coordinator.controls.learning:
            await coordinator.controls.learning.async_save()
        if coordinator.diagnostics:
            await coordinator.diagnostics.async_save()
    return unloaded


def _fix_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Geef entiteiten zonder 'next_homey_' in hun ID alsnog dat voorvoegsel.

    Kan voorkomen als een entiteit ooit is aangemaakt zonder gekoppeld apparaat
    (dan ontbreekt de apparaatnaam in het ID, bijv. sensor.health_status).
    Een ID dat al bezet is, of door de gebruiker zelf is gekozen en geen
    standaardnaam lijkt, blijft ongemoeid.
    """
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415
    import logging  # noqa: PLC0415

    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        domain, object_id = ent.entity_id.split(".", 1)
        if object_id.startswith("next_homey") or ent.disabled_by is not None:
            continue
        new_id = f"{domain}.next_homey_{object_id}"
        if registry.async_get(new_id) is None and hass.states.get(new_id) is None:
            registry.async_update_entity(ent.entity_id, new_entity_id=new_id)
            logging.getLogger(__name__).info("Entiteit %s hernoemd naar %s", ent.entity_id, new_id)
