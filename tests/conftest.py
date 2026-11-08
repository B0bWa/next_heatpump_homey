"""Testopzet: nep-Modbus-client zodat de integratie zonder warmtepomp draait."""
from __future__ import annotations

import pytest

pytest_plugins = ["pytest_homeassistant_custom_component"]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class _Result:
    def __init__(self, registers=None, error=False):
        self.registers = registers or []
        self._error = error

    def isError(self):
        return self._error


class FakeUnit:
    """Registerinhoud van een denkbeeldige R290-unit.

    Alles wat niet in `regs` staat, wordt behandeld als 'niet ondersteund'
    (Modbus illegal data address), net als bij een echte unit.
    """

    def __init__(self):
        self.regs: dict[int, int] = {}
        self.writes: list[tuple[int, int]] = []
        # Statusregisters 0x0000-0x0009: machine draait, één fout actief
        for a in range(0x0000, 0x000A):
            self.regs[a] = 0
        self.regs[0x0000] = 0x4000           # Unit Operation
        self.regs[0x0004] = 0x0004           # fout 3: plaatwisselaar-sensor
        self.regs[0x0027] = 45
        for a in range(0x0040, 0x005E):
            self.regs[a] = 20
        self.regs[0x005C] = 120              # 1,20 kW
        self.regs[0x0085] = 3200
        for a in range(0x00FA, 0x0100):
            self.regs[a] = 50
        # 0x0019-0x001F (relais) en 0x0072-0x007D (zones) bewust NIET aanwezig
        for a in range(0x0100, 0x0210):
            self.regs[a] = 1
        self.regs[0x0116] = (-7) & 0xFFFF
        self.regs[0x0177] = 3                # R290
        for a in range(0x0300, 0x031A):
            self.regs[a] = 1
        self.regs[0x0301] = 45
        self.regs[0x0330] = 0
        self.regs[0x0331] = 0
        self.regs[0x0332] = 0
        self.regs[0x033E] = 0
        for a in range(0x0360, 0x0364):
            self.regs[a] = 100
        for a in range(0x0800, 0x081A):
            self.regs[a] = 1


UNIT = FakeUnit()


class FakeClient:
    def __init__(self, host=None, port=None, timeout=None, retries=None, **kw):
        self.connected = False

    def connect(self):
        self.connected = True
        return True

    def close(self):
        self.connected = False

    def read_holding_registers(self, address, count=1, device_id=1, **kw):
        vals = []
        for a in range(address, address + count):
            if a not in UNIT.regs:
                return _Result(error=True)
            vals.append(UNIT.regs[a])
        return _Result(vals)

    def write_register(self, address, value, device_id=1, **kw):
        UNIT.writes.append((address, value))
        UNIT.regs[address] = value & 0xFFFF
        return _Result([value])


@pytest.fixture
def fake_modbus(monkeypatch):
    import pymodbus.client
    from custom_components.next_heatpump_homey import coordinator

    monkeypatch.setattr(pymodbus.client, "ModbusTcpClient", FakeClient)
    monkeypatch.setattr(coordinator, "REQUEST_DELAY", 0)
    monkeypatch.setattr(coordinator, "REQUEST_DELAY_JITTER", 0)
    UNIT.__init__()
    return UNIT
