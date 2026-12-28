/* Electrical topology preflight for schematic-level planning.
 * Not DRC, LVS, PEX or transistor simulation. */
(function(root){
'use strict';
function diagnose(spec){
 const findings=[],add=(severity,code,message,device)=>findings.push({severity,code,message,device:device||null});
 const devices=spec.devices||[],nets=new Map(),ids=new Set(),power=new Set((spec.ports&&spec.ports.power)||['VDD','vdd']),ground=new Set((spec.ports&&spec.ports.ground)||['GND','VSS','0']);
 const rail=n=>power.has(n)?'P':ground.has(n)?'G':null;
 for(const d of devices){
  if(!d.name||ids.has(d.name))add('error','DEVICE_ID','缺失或重复的器件名',d.name);
  ids.add(d.name);
  const pins=d.pins||{},kind=String(d.kind||'').toLowerCase();
  if(['nmos','pmos'].includes(kind)){
   for(const k of ['d','g','s','b'])if(!pins[k])add('error','MOS_PIN','MOS 缺少 '+k+' 端子',d.name);
   if(pins.b&&pins.s&&pins.b!==pins.s)add('warning','BULK_SOURCE','体端与源端不同；需确认井结构和体偏置',d.name);
   if(kind==='pmos'&&rail(pins.b)==='G')add('error','PMOS_BULK','PMOS 体端连接到地网',d.name);
   if(kind==='nmos'&&rail(pins.b)==='P')add('error','NMOS_BULK','NMOS 体端连接到电源网',d.name);
   if(pins.g&&pins.g===pins.s)add('warning','GATE_SOURCE','MOS 栅极与源极同网；检查是否预期',d.name);
  }
  if(['r','c','l'].includes(kind)&&Object.keys(pins).length!==2)add('error','PASSIVE_PINS','二端器件端子数不等于 2',d.name);
  for(const [pin,net] of Object.entries(pins)){
   if(typeof net!=='string'||!net.trim()){add('error','EMPTY_NET','空网名或非字符串网名',d.name);continue}
   if(!nets.has(net))nets.set(net,[]);
   nets.get(net).push({device:d.name,pin,kind});
  }
 }
 for(const [net,term] of nets){
  if(power.has(net)&&ground.has(net))add('error','RAIL_ALIAS','同一网被同时声明为电源和地: '+net);
  if(term.length===1&&!((spec.ports&&Object.values(spec.ports).flat()||[]).includes(net)))
   add('warning','SINGLE_TERMINAL','仅一个器件端子使用网络 '+net,term[0].device);
  if(term.length>=2&&term.every(t=>t.pin==='g'))add('warning','GATE_ONLY','网络 '+net+' 只连接 MOS 栅极；检查驱动端');
 }
 for(const d of devices){
  const p=d.pins||{},k=String(d.kind||'').toLowerCase();
  if(k==='pmos'&&rail(p.s)==='G')add('warning','PMOS_SOURCE_RAIL','PMOS 源端直接接地，确认拓扑',d.name);
  if(k==='nmos'&&rail(p.s)==='P')add('warning','NMOS_SOURCE_RAIL','NMOS 源端直接接电源，确认拓扑',d.name);
 }
 // A genuine CMOS inverter requires complementary gate/drain connections.
 const byGate=new Map();
 for(const d of devices)if(['nmos','pmos'].includes(String(d.kind).toLowerCase())&&d.pins&&d.pins.g){
  const key=d.pins.g+'|'+d.pins.d;if(!byGate.has(key))byGate.set(key,[]);byGate.get(key).push(d);
 }
 const inverters=[];
 for(const group of byGate.values()){
  const p=group.find(d=>d.kind.toLowerCase()==='pmos'&&power.has(d.pins.s)&&power.has(d.pins.b));
  const n=group.find(d=>d.kind.toLowerCase()==='nmos'&&ground.has(d.pins.s)&&ground.has(d.pins.b));
  if(p&&n)inverters.push({pmos:p.name,nmos:n.name,input:p.pins.g,output:p.pins.d});
 }
 return {findings,summary:{errors:findings.filter(f=>f.severity==='error').length,warnings:findings.filter(f=>f.severity==='warning').length,recognizedInverters:inverters.length,devices:devices.length,nets:nets.size},recognized:{inverters},verification:{topologyPreflight:'HEURISTIC_ONLY',DRC:'NOT_RUN',LVS:'NOT_RUN',PEX:'NOT_RUN'}};
}
root.CMOSPreflight={diagnose};
})(typeof window!=='undefined'?window:globalThis);
