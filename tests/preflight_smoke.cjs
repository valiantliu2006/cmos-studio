const fs=require('fs'),vm=require('vm'),assert=require('assert');
const ctx={};ctx.window=ctx;vm.createContext(ctx);
vm.runInContext(fs.readFileSync('viewer/electrical_preflight.js','utf8'),ctx);
for(const file of ['exp1_common_source.json','exp2_two_stage_opamp.json','exp3_divider_blocks.json']){
  const spec=JSON.parse(fs.readFileSync('viewer/fixtures/'+file,'utf8'));
  const result=ctx.CMOSPreflight.diagnose(spec);
  assert.strictEqual(result.summary.errors,0,file+': unexpected topology hard error '+JSON.stringify(result.findings));
  assert(result.summary.devices>0);
  console.log(file,JSON.stringify(result.summary));
}
const bad={devices:[{name:'P',kind:'pmos',pins:{d:'Y',g:'A',s:'VDD',b:'GND'}}],ports:{power:['VDD'],ground:['GND']}};
assert(ctx.CMOSPreflight.diagnose(bad).findings.some(f=>f.code==='PMOS_BULK'));
console.log('Electrical preflight smoke tests passed');
