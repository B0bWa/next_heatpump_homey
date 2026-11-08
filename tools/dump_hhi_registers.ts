// Pad naar adlar-modbus-registers.ts uit een clone van hhi/org.hhi.adlar-heatpump-modbus
import * as R from '../../org.hhi.adlar-heatpump-modbus/lib/modbus/protocol/adlar-modbus-registers';
const out: Record<string, unknown> = {};
for (const [k, v] of Object.entries(R)) { if (typeof v !== 'function') out[k] = v; }
console.log(JSON.stringify(out, null, 1));
