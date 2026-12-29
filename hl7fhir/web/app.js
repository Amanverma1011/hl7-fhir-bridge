/*
 *  Demo page: converts a message in the browser
 *  Created On 29 December 2026
 */

"use strict";
const SAMPLES = {
  "adt_a01": "MSH|^~\\&|EPIC|CITYHOSP|HL7FHIRBRIDGE|CITYHOSP|20261105083000+0530||ADT^A01^ADT_A01|MSG00001|P|2.5.1\nEVN|A01|20261105083000+0530\nPID|1||MRN100234^^^CITYHOSP^MR~INS-778812^^^STARHEALTH^MB||Sharma^Priya^K^^Ms.^^L||19900214|F|||12 MG Road^Apt 4B^Bengaluru^KA^560001^IND^H||^PRN^PH^^91^80^41234567~^NET^Internet^priya.sharma@example.com|^WPN^PH^^91^80^49876543||M\nPV1|1|I|CARDIO^0412^A^CITYHOSP|E|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP|||CAR||||7|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP||V20261105-01^^^CITYHOSP^VN|||||||||||||||||||||||||20261105081500+0530\nAL1|1|DA|7980^Penicillin G^RXNORM|SV|Hives~Shortness of breath\nDG1|1||I21.4^Non-ST elevation (NSTEMI) myocardial infarction^I10||20261105083000+0530|A\n",
  "adt_a03": "MSH|^~\\&|EPIC|CITYHOSP|HL7FHIRBRIDGE|CITYHOSP|20261109113500+0530||ADT^A03^ADT_A03|MSG00002|P|2.5.1\nEVN|A03|20261109113500+0530\nPID|1||MRN100234^^^CITYHOSP^MR||Sharma^Priya^K^^Ms.^^L||19900214|F\nPV1|1|I|CARDIO^0412^A^CITYHOSP|E|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP|||CAR||||7|||D4521^Rao^Anil^^^Dr.^MD^^CITYHOSP||V20261105-01^^^CITYHOSP^VN|||||||||||||||||01||||||||20261105081500+0530|20261109113000+0530\nDG1|1||I21.4^Non-ST elevation (NSTEMI) myocardial infarction^I10||20261109110000+0530|F\n",
  "oru_r01": "MSH|^~\\&|LIS|CITYLAB|HL7FHIRBRIDGE|CITYHOSP|20261105101500+0530||ORU^R01^ORU_R01|LAB778899|P|2.5.1\nPID|1||MRN100234^^^CITYHOSP^MR||Sharma^Priya||19900214|F\nPV1|1|I|CARDIO^0412^A^CITYHOSP||||||||||||||||V20261105-01^^^CITYHOSP^VN|||||||||||||||||||||||||20261105081500+0530\nORC|RE|ORD5521^EPIC|FIL9981^LIS\nOBR|1|ORD5521^EPIC|FIL9981^LIS|57698-3^Lipid panel with direct LDL - Serum or Plasma^LN|||20261105090000+0530|||||||||D4521^Rao^Anil^^^Dr.||||||20261105101000+0530||CH|F\nNTE|1||Fasting sample (12 hours).\nOBX|1|NM|2093-3^Cholesterol [Mass/volume] in Serum or Plasma^LN||245|mg/dL^mg/dL^UCUM|<200|H|||F|||20261105090000+0530\nOBX|2|NM|2571-8^Triglyceride [Mass/volume] in Serum or Plasma^LN||150|mg/dL^mg/dL^UCUM|<150|N|||F|||20261105090000+0530\nOBX|3|NM|18262-6^Cholesterol in LDL [Mass/volume] in Serum or Plasma by Direct assay^LN||162|mg/dL^mg/dL^UCUM|<100|H|||F|||20261105090000+0530\nOBX|4|NM|2085-9^Cholesterol in HDL [Mass/volume] in Serum or Plasma^LN||38|mg/dL^mg/dL^UCUM|>40|L|||F|||20261105090000+0530\nORC|RE|ORD5522^EPIC|FIL9982^LIS\nOBR|2|ORD5522^EPIC|FIL9982^LIS|10839-9^Troponin I.cardiac [Mass/volume] in Serum or Plasma^LN|||20261105090000+0530|||||||||D4521^Rao^Anil^^^Dr.||||||20261105101000+0530||CH|F\nOBX|1|NM|10839-9^Troponin I.cardiac [Mass/volume] in Serum or Plasma^LN||2.31|ng/mL^ng/mL^UCUM|0.00-0.04|HH|||F|||20261105090000+0530\nNTE|1||Critical value phoned to Dr. Rao at 10:12 and read back.\n"
};

function byId(id) {
  return document.getElementById(id);
}

function conceptText(concept) {
  if (!concept) return undefined;
  if (concept.text) return concept.text;
  return concept.coding && concept.coding[0] ? concept.coding[0].display : undefined;
}

function personName(person) {
  if (!person.name) return undefined;
  const { prefix = [], given = [], family } = person.name[0];
  return [...prefix, ...given, family].filter(Boolean).join(" ");
}

function describe(resource) {
  const type = resource.resourceType;
  if (type == "Patient") return [personName(resource), resource.gender, resource.birthDate];
  if (type == "Practitioner") return [personName(resource)];
  if (type == "Encounter") return [resource.status, resource.class.display, resource.period && resource.period.start];
  if (type == "Observation") {
    const quantity = resource.valueQuantity;
    const value = quantity ? [quantity.value, quantity.unit].filter((part) => part != undefined).join(" ") : resource.valueString;
    return [conceptText(resource.code), value, resource.interpretation && conceptText(resource.interpretation[0])];
  }
  return [conceptText(resource.code)];
}

function makeRow(entry) {
  const row = document.createElement("tr");
  const cells = [entry.resource.resourceType, describe(entry.resource).filter(Boolean).join(" · "), entry.request.method];
  // as text, not as html: it comes from the message
  for (const text of cells) row.appendChild(document.createElement("td")).textContent = text;
  return row;
}

function showStatus(text, good) {
  byId("st").textContent = text;
  byId("st").className = good ? "ok" : "bad";
}

function showSample(event) {
  byId("msg").value = SAMPLES[event.currentTarget.dataset.s];
  showStatus("", true);
}

async function convertMessage() {
  const body = byId("msg").value.replace(/\r?\n/g, "\r");
  const answer = await fetch("/convert", { method: "POST", headers: { "content-type": "text/plain" }, body });
  const text = await answer.text();
  const result = JSON.parse(text);
  if (!answer.ok) {
    byId("res").replaceChildren();
    byId("json").textContent = text;
    showStatus(result.issue[0].diagnostics, false);
    return;
  }
  byId("json").textContent = JSON.stringify(result, null, 2);
  byId("res").replaceChildren(...result.entry.map((entry) => makeRow(entry)));
  showStatus(`${result.entry.length} resources in one transaction Bundle`, true);
}

function showFailure() {
  showStatus("The conversion did not work", false);
}

byId("msg").value = SAMPLES.adt_a01;
for (const button of document.querySelectorAll("[data-s]")) button.addEventListener("click", showSample);
byId("go").addEventListener("click", convertMessage);
window.addEventListener("unhandledrejection", showFailure);
