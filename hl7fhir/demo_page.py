# ruff: noqa: E501  (the inline HTML page has long lines)
"""Browser demo served at /: paste or pick an HL7 v2 message and see the FHIR R4 Bundle it becomes."""

from __future__ import annotations

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HL7 v2 to FHIR R4 Bridge - Live demo</title>
<style>
:root{--bg:#0b1220;--card:#131c2e;--line:#22304a;--txt:#e6edf7;--mut:#93a4bf;--acc:#f59e0b;--bad:#f87171;--ok:#34d399}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--txt)}
header{padding:28px 20px 8px;max-width:1100px;margin:auto}h1{margin:0 0 6px;font-size:26px}header p{margin:0;color:var(--mut)}
main{max-width:1100px;margin:auto;padding:16px 20px 40px;display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:860px){main{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px;min-width:0}
.card h2{margin:0 0 8px;font-size:17px}
button{background:var(--acc);color:#1d1300;border:0;border-radius:8px;padding:9px 14px;font-weight:600;cursor:pointer}
button.sec{background:transparent;color:var(--acc);border:1px solid var(--acc);padding:6px 10px;font-weight:500}
textarea{width:100%;min-height:260px;background:#0e1626;border:1px solid var(--line);color:var(--txt);border-radius:10px;padding:10px;font:12.5px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre;overflow:auto}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
table{width:100%;border-collapse:collapse;font-size:13.5px;margin-bottom:10px}td,th{border-bottom:1px solid var(--line);padding:6px 4px;text-align:left;vertical-align:top}th{color:var(--mut);font-weight:500}
pre{background:#0e1626;border:1px solid var(--line);border-radius:10px;padding:10px;overflow:auto;font-size:12px;max-height:360px;margin:0}
.ok{color:var(--ok)}.bad{color:var(--bad)}a{color:var(--acc)}footer{max-width:1100px;margin:auto;padding:0 20px 30px;color:var(--mut);font-size:13px}
</style></head><body>
<header><h1>HL7 v2 to FHIR R4 Bridge</h1>
<p>Hospital systems still send HL7 v2 messages; modern health apps expect FHIR. Pick a sample or paste your own message and convert it. <a href="/docs">API docs</a></p>
<p style="font-size:13px;margin-top:6px;color:var(--mut)">Free hosting: the first request after a quiet spell can take up to a minute.</p></header>
<main>
<section class="card"><h2>HL7 v2 message</h2>
<div class="row"><button class="sec" data-s="adt_a01">ADT^A01 admission</button><button class="sec" data-s="adt_a03">ADT^A03 discharge</button><button class="sec" data-s="oru_r01">ORU^R01 lab results</button></div>
<textarea id="msg" spellcheck="false"></textarea>
<div class="row" style="margin-top:10px"><button id="go">Convert to FHIR</button><span id="st"></span></div></section>
<section class="card"><h2>FHIR R4 transaction Bundle</h2>
<table><thead><tr><th>Resource</th><th>Summary</th><th>Request</th></tr></thead><tbody id="res"><tr><td colspan=3 style="color:var(--mut)">Convert a message to see the resources.</td></tr></tbody></table>
<pre id="json"></pre></section>
</main>
<footer>Built by Aman Verma · <a href="https://github.com/Amanverma1011/hl7-fhir-bridge">Source on GitHub</a></footer>
<script>
const S={"adt_a01": "MSH|^~\\\\&|EPIC|CITYHOSP|HL7FHIRBRIDGE|CITYHOSP|20261105083000+0530||ADT^A01^ADT_A01|MSG00001|P|2.5.1\\rEVN|A01|20261105083000+0530\\rPID|1||MRN100234^^^CITYHOSP^MR~INS-778812^^^STARHEALTH^MB||Sharma^Priya^K^^Ms.^^L||19900214|F|||12 MG Road^Apt 4B^Bengaluru^KA^560001^IND^H||^PRN^PH^^91^80^41234567~^NET^Internet^priya.sharma@example.com|^WPN^PH^^91^80^49876543||M\\rPV1|1|I|CARDIO^0412^A^CITYHOSP|E|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP|||CAR||||7|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP||V20261105-01^^^CITYHOSP^VN|||||||||||||||||||||||||20261105081500+0530\\rAL1|1|DA|7980^Penicillin G^RXNORM|SV|Hives~Shortness of breath\\rDG1|1||I21.4^Non-ST elevation (NSTEMI) myocardial infarction^I10||20261105083000+0530|A\\r", "adt_a03": "MSH|^~\\\\&|EPIC|CITYHOSP|HL7FHIRBRIDGE|CITYHOSP|20261109113500+0530||ADT^A03^ADT_A03|MSG00002|P|2.5.1\\rEVN|A03|20261109113500+0530\\rPID|1||MRN100234^^^CITYHOSP^MR||Sharma^Priya^K^^Ms.^^L||19900214|F\\rPV1|1|I|CARDIO^0412^A^CITYHOSP|E|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP|||CAR||||7|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP||V20261105-01^^^CITYHOSP^VN|||||||||||||||||01||||||||20261105081500+0530|20261109113000+0530\\rDG1|1||I21.4^Non-ST elevation (NSTEMI) myocardial infarction^I10||20261109110000+0530|F\\r", "oru_r01": "MSH|^~\\\\&|LIS|CITYLAB|HL7FHIRBRIDGE|CITYHOSP|20261105101500+0530||ORU^R01^ORU_R01|LAB778899|P|2.5.1\\rPID|1||MRN100234^^^CITYHOSP^MR||Sharma^Priya||19900214|F\\rPV1|1|I|CARDIO^0412^A^CITYHOSP||||||||||||||||V20261105-01^^^CITYHOSP^VN|||||||||||||||||||||||||20261105081500+0530\\rORC|RE|ORD5521^EPIC|FIL9981^LIS\\rOBR|1|ORD5521^EPIC|FIL9981^LIS|57698-3^Lipid panel with direct LDL - Serum or Plasma^LN|||20261105090000+0530|||||||||D4521^Rao^Anil^^^Dr.||||||20261105101000+0530||CH|F\\rNTE|1||Fasting sample (12 hours).\\rOBX|1|NM|2093-3^Cholesterol [Mass/volume] in Serum or Plasma^LN||245|mg/dL^mg/dL^UCUM|<200|H|||F|||20261105090000+0530\\rOBX|2|NM|2571-8^Triglyceride [Mass/volume] in Serum or Plasma^LN||150|mg/dL^mg/dL^UCUM|<150|N|||F|||20261105090000+0530\\rOBX|3|NM|18262-6^Cholesterol in LDL [Mass/volume] in Serum or Plasma by Direct assay^LN||162|mg/dL^mg/dL^UCUM|<100|H|||F|||20261105090000+0530\\rOBX|4|NM|2085-9^Cholesterol in HDL [Mass/volume] in Serum or Plasma^LN||38|mg/dL^mg/dL^UCUM|>40|L|||F|||20261105090000+0530\\rORC|RE|ORD5522^EPIC|FIL9982^LIS\\rOBR|2|ORD5522^EPIC|FIL9982^LIS|10839-9^Troponin I.cardiac [Mass/volume] in Serum or Plasma^LN|||20261105090000+0530|||||||||D4521^Rao^Anil^^^Dr.||||||20261105101000+0530||CH|F\\rOBX|1|NM|10839-9^Troponin I.cardiac [Mass/volume] in Serum or Plasma^LN||2.31|ng/mL^ng/mL^UCUM|0.00-0.04|HH|||F|||20261105090000+0530\\rNTE|1||Critical value phoned to Dr. Rao at 10:12 and read back.\\r"};const $=id=>document.getElementById(id);
const show=t=>t.replace(/\\r/g,'\\n');$('msg').value=show(S.adt_a01);
document.querySelectorAll('[data-s]').forEach(b=>b.onclick=()=>{$('msg').value=show(S[b.dataset.s]);$('st').textContent=''});
function summary(r){const t=r.resourceType;try{
 if(t==='Patient'){const n=(r.name||[])[0]||{};return [((n.given||[]).join(' ')+' '+(n.family||'')).trim(),r.gender,r.birthDate].filter(Boolean).join(' · ')}
 if(t==='Encounter')return [r.status,r.class&&(r.class.display||r.class.code),r.period&&r.period.start].filter(Boolean).join(' · ');
 if(t==='Observation'){const c=r.code&&(r.code.text||((r.code.coding||[])[0]||{}).display);const v=r.valueQuantity?r.valueQuantity.value+' '+(r.valueQuantity.unit||''):(r.valueString||'');return [c,v,r.interpretation&&((r.interpretation[0].coding||[])[0]||{}).code].filter(Boolean).join(' · ')}
 if(t==='AllergyIntolerance')return (r.code&&(r.code.text||((r.code.coding||[])[0]||{}).display))||'';
 if(t==='Condition')return (r.code&&(r.code.text||((r.code.coding||[])[0]||{}).display))||'';
 if(t==='DiagnosticReport')return (r.code&&(r.code.text||((r.code.coding||[])[0]||{}).display))||r.status||'';
 if(t==='Practitioner'){const n=(r.name||[])[0]||{};return ((n.prefix||[]).join(' ')+' '+(n.given||[]).join(' ')+' '+(n.family||'')).trim()}
 return r.id||''}catch(e){return ''}}
$('go').onclick=async()=>{$('st').textContent='Converting…';const body=$('msg').value.replace(/\\r?\\n/g,'\\r');
 const r=await fetch('/convert',{method:'POST',headers:{'content-type':'text/plain'},body});const b=await r.json().catch(()=>null);
 $('json').textContent=JSON.stringify(b,null,2);
 if(!r.ok||!b||b.resourceType!=='Bundle'){$('st').innerHTML='<span class=bad>HTTP '+r.status+': '+((b&&b.issue&&b.issue[0].diagnostics)||'conversion failed')+'</span>';$('res').innerHTML='';return}
 const rows=(b.entry||[]).map(e=>'<tr><td>'+e.resource.resourceType+'</td><td>'+(summary(e.resource)||'')+'</td><td>'+((e.request&&e.request.method)||'')+'</td></tr>');
 $('res').innerHTML=rows.join('');$('st').innerHTML='<span class=ok>'+(b.entry||[]).length+' resources in one transaction Bundle</span>'};
</script></body></html>"""
