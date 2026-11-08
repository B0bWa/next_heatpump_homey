"""Genereer hhi_registers.py uit de JSON-dump van de HHI-registerkaart."""
import json, re, sys, pprint
d = json.load(open(sys.argv[1]))
OUT = sys.argv[2]

def title(key):
    s = key.replace('_', ' ').lower()
    s = re.sub(r'\b(hx|hw|dhw|ahs|eev|evi|ipm|pfc|dc|ac|wp|sg|t\d)\b', lambda m: m.group(0).upper(), s)
    return s[:1].upper() + s[1:]

# ---------- status/fault/relay/switch bitmasks ----------
prefix = {
    'runningStatus1': 'Status', 'runningStatus2': 'Status 2', 'faultState1': 'Error',
    'faultState2': 'Error', 'faultState3': 'Error', 'sys1FaultState1': 'Error',
    'sys1FaultState2': 'Error', 'sys1DriveFault1': 'Drive error', 'sys1DriveFault2': 'Drive error',
    'sys1DriveFault3': 'Drive error', 'relayOutput1': 'Output', 'relayOutput2': 'Output',
    'relayOutput3': 'Output', 'relayOutput4': 'Output', 'switchPortState1': 'Input',
    'switchPortState2': 'Input', 'switchPortState3': 'Input',
}
status = []
for key, reg in d['STATUS_REGISTER_MAP'].items():
    if 'bits' not in reg:
        continue
    kind = 'problem' if 'ault' in key else ('running' if key.startswith('running') else 'io')
    bits = [(int(mask), f"{prefix[key]}: {title(name)}") for name, mask in reg['bits'].items()]
    status.append((int(reg['address']), kind, sorted(bits)))

# ---------- sensors ----------
sensors = []
for key, r in d['SENSOR_REGISTERS'].items():
    sensors.append(dict(address=r['address'], key=key, name=r['name'], unit=r.get('unit'),
                        multiply=r.get('multiply', 1)))

# ---------- options uit desc ----------
def parse_options(p):
    desc = p.get('desc') or ''
    mn, mx = p.get('min'), p.get('max')
    if mn is None or mx is None or mx - mn > 12:
        return None
    opts = {}
    for chunk in re.split(r'[,;]\s*(?=-?\d+\s*=)', desc):
        m = re.search(r'(-?\d+)\s*=\s*(.+)$', chunk.strip())
        if not m:
            continue
        v = int(m.group(1))
        label = re.split(r'\.\s|\s+NB\b', m.group(2))[0].strip().rstrip('., ')
        if mn <= v <= mx and v not in opts and label:
            opts[v] = label
    if len(opts) >= 2:
        return opts
    return None

params = []
def add(group, items, prefix_re):
    for key, p in items.items():
        m = re.match(prefix_re, key)
        code = m.group(1) if m else ''
        params.append(dict(
            address=p['address'], code=code, group=group, name=p['name'],
            unit=p.get('unit'), min=p.get('min'), max=p.get('max'), default=p.get('default'),
            options=parse_options(p), desc=(p.get('desc') or '').strip() or None,
        ))
add('P', d['P_PARAMETERS'], r'(P\d+)')
add('P', d['P_WORKING_CONDITIONS'], r'(P\d+)')
add('P', d['P_PARAMETERS_EXTRA'], r'(P\d+)')
add('L', d['L_PARAMETERS'], r'(L\d+)')
seen = {}
for p in params:
    seen.setdefault(p['address'], p)
params = sorted(seen.values(), key=lambda p: p['address'])

def bits(name):
    return sorted((int(v), title(k)) for k, v in d[name].items())

with open(OUT, 'w') as f:
    f.write('"""Registerkaart afgeleid van de Homey-app van HHI.\n\n'
            'AUTOMATISCH GEGENEREERD uit lib/modbus/protocol/adlar-modbus-registers.ts\n'
            '(https://github.com/hhi/org.hhi.adlar-heatpump-modbus, registerkaart v2.2).\n'
            'Niet met de hand aanpassen; correcties horen in const.py of in de generator.\n\n'
            'Schaling: temperaturen in P-/L-parameters zijn hier RUWE waarden in hele graden\n'
            '(x1), conform de validatie op de R290-uitvoering (zie const.py). De Homey-app\n'
            'rekent bij R290 met x0,1 - dat klopt niet voor deze unit.\n"""\n\n')
    f.write('# (register, soort, [(bitmasker, naam), ...])  soort: running | problem | io\n')
    f.write('HHI_STATUS_REGISTERS = ' + pprint.pformat(status, width=100) + '\n\n')
    f.write('# Alle sensorregisters 0x0040-0x00FF uit de HHI-kaart\n')
    f.write('HHI_SENSORS = ' + pprint.pformat(sensors, width=100, sort_dicts=False) + '\n\n')
    f.write('# Unit Control (0x0330) en Load Forcing (0x0331) bitmaskers\n')
    f.write('HHI_UNIT_CONTROL_BITS = ' + pprint.pformat(bits('UNIT_CONTROL_BITS')) + '\n')
    f.write('HHI_LOAD_FORCING_BITS = ' + pprint.pformat(bits('LOAD_FORCING_BITS')) + '\n\n')
    f.write('# P- en L-parameters. min/max/default zijn RUWE registerwaarden.\n')
    f.write('HHI_PARAMETERS = ' + pprint.pformat(params, width=110, sort_dicts=False) + '\n')
print(len(status), 'statusregisters,', len(sensors), 'sensoren,', len(params), 'parameters,',
      sum(1 for p in params if p['options']), 'met keuzelijst')
