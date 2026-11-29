// Exercise the presentation logic with fresh synthetic broker rows.
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const elements = new Map();
const element = () => ({
  children: [], textContent: "", value: "promote",
  addEventListener() {},
  setAttribute(name, value) { this[name] = value; },
  replaceChildren() { this.children = []; },
  append(...children) { this.children.push(...children); },
  prepend(child) { this.children.unshift(child); }
});
const document = {
  createElement: element,
  getElementById(id) {
    if (!elements.has(id)) {
      elements.set(id, element());
    }
    return elements.get(id);
  }
};
const context = vm.createContext({
  document, requestAnimationFrame() {},
  ResizeObserver: class { observe() {} }
});
const evaluate = source => vm.runInContext(source, context);
const shown = id => document.getElementById(id).textContent;
evaluate(fs.readFileSync(require("node:path").join(__dirname, "../web/app.js"), "utf8"));
evaluate(`reset(); accept({type: "meta", schema: 1, backend: "host-posix-pipes"}, true);
accept({type: "summary", samples: 1, outputs: 1}, true);`);
assert.equal(shown("continuity-counts"), "Unavailable");
assert.equal(shown("continuity-gap"), "—");
evaluate(`reset(); accept({type: "meta", schema: 1, backend: "qnx-native-ipc", requested_inputs: 8}, false, {source: "board"});
accept({type: "sample", sequence: 4, time_s: .4, truth: 10, output: 10, decision_latency_ms: 1,
    release_lateness_ms: 2, nominal_slot: 6, nominal_grid_lateness_ms: 4, acquisition_interval_ms: 100});
accept({type: "summary", samples: 4, acquired_inputs: 4, requested_inputs: 8, selected_outputs: 3,
    missing_selected_outputs: 1, skipped_nominal_slots: 2, initial_unoccupied_slots: 0, unprocessed_inputs: 4,
    max_selected_interval_ms: 120, effective_selected_rate_hz: 10, max_acquisition_interval_ms: 130,
    max_scheduling_lateness_ms: 5, max_nominal_grid_lateness_ms: 8, decision_deadline_misses: 0}, false, {source: "board"});`);
assert.match(shown("continuity-counts"), /4 \/ 8 acquired.*3 selected.*1 missing.*4 unprocessed/);
assert.equal(shown("continuity-gap"), "120.00 ms / 10.00 Hz");
assert.equal(shown("continuity-acquisition"), "100.00 ms / 130.00 ms");
assert.equal(shown("continuity-scheduling"), "2.00 ms / 5.00 ms");
assert.equal(shown("continuity-nominal"), "4.00 ms / 8.00 ms");
assert.equal(shown("continuity-slots"), "2 / 0");
assert.equal(shown("outputs"), 3);
evaluate(`const terminal = records[records.length - 1];
reset(); accept({type: "meta", schema: 1, backend: "qnx-native-ipc", requested_inputs: 8},
    false, {source: "board"});
accept(terminal, false, {source: "board"});`);
assert.equal(shown("continuity-acquisition"), "— / 130.00 ms");
evaluate(`reset(); const relay = {source: "board"};
accept({type: "meta", schema: 1, backend: "qnx-native-ipc"}, false, relay);
accept({type: "sample", sequence: 4, time_s: .4, truth: 10, output: 10, decision_latency_ms: 1}, false, relay);`);
assert.equal(shown("outputs-label"), "Selected outputs (relay window)");
assert.equal(shown("missing-label"), "Missing outputs (relay window)");
evaluate(`accept(terminal, false, relay);`);
assert.equal(shown("outputs-label"), "Selected outputs (broker total)");
assert.equal(shown("missing-label"), "Missing outputs (broker total)");

const eventRows = () => document.getElementById("events").children.map(item => [
  item.children[0].textContent, item.children[1].textContent,
  item.children[1].children[0].textContent
]);
evaluate(`const deliverySample = {
  type: "sample", sequence: 5, time_s: .5, truth: 10, output: 10, decision_latency_ms: 1,
  source: "candidate", phase: "failed", event: "candidate_committed", reason: "probation_passed",
  output_delivered: false, output_delivery_error: "output_reader_disconnected"
};
const deliverySummary = {type: "summary", phase: "failed", samples: 5, selected_outputs: 5,
  missing_selected_outputs: 0, last_selected_sequence: 5, output_delivery_error: "output_reader_disconnected"};
`);
for (const [replay, board, sample, late] of [
  [false, false, true, false], [true, false, true, true], [false, true, true, false],
  [false, true, false, true], [true, false, false, false]
]) {
  evaluate(`reset(); {
    const board = ${board ? "relay" : "null"};
    accept({type: "meta", schema: 1, backend: "qnx-native-ipc"}, ${replay}, board);
    const error = ${late ? '"output_write_returned_after_deadline"' : '"output_reader_disconnected"'};
    const outcome = ${board} ? {authority_source: "none", authority_event: "output_stopped"} : {};
    if (${sample}) accept({...deliverySample, ...outcome, output_delivered: ${late},
      output_delivery_error: error}, ${replay}, board);
  }`);
  if (sample) {
    assert.equal(shown("owner"), "None");
    assert.equal(shown("outputs"), 1);
    assert.equal(shown("missing"), 0);
  }
  evaluate(`accept({...deliverySummary, output_delivery_error:
    ${late ? '"output_write_returned_after_deadline"' : '"output_reader_disconnected"'}}, ${replay}, ${board ? "relay" : "null"});`);
  assert.equal(shown("phase").toLowerCase(), "failed");
  assert.equal(shown("owner"), "None");
  assert.equal(shown("baseline-role"), "Stopped");
  assert.equal(shown("candidate-role"), "Stopped");
  assert.equal(shown("outputs"), 5);
  assert.equal(shown("missing"), 0);
  assert.deepEqual(eventRows(), [["#5", "output stopped",
    late ? "output write returned after deadline" : "output reader disconnected"]]);
  if (sample) assert.equal(evaluate("records[1].event"), "candidate_committed");
}
evaluate(`accept({type: "error", message: "shadow-demo: output_reader_disconnected last_selected_sequence=5"});`);
assert.equal(eventRows().length, 1);
assert.equal(evaluate("records[records.length - 1].type"), "summary");
evaluate(`reset(); accept({...deliverySample, phase: "committed", output_delivered: true,
  output_delivery_error: null});`);
assert.equal(shown("owner"), "candidate");
assert.deepEqual(eventRows(), [["#5", "candidate committed", "probation passed"]]);
evaluate(`reset(); accept({type: "summary", phase: "committed", samples: 5, outputs: 5,
  missing_outputs: 0}, true);`);
assert.equal(shown("phase"), "committed");
assert.equal(shown("owner"), "candidate");
assert.equal(shown("candidate-role"), "Active");
assert.deepEqual(eventRows(), []);
evaluate(`reset(); accept({type: "meta", schema: 2, backend: "qnx-native-ipc"}, false, relay);
accept({...deliverySample, sequence: 4, phase: "probation", event: "candidate_promoted",
  reason: "qualification_passed", output_delivery_error: null}, false, relay);
accept({...deliverySummary, authority_source: "none"}, false, relay);`);
assert.equal(shown("owner"), "None");
assert.deepEqual(eventRows(), [
  ["#5", "output stopped", "output reader disconnected"],
  ["#4", "candidate promoted", "qualification passed"]
]);

evaluate(`reset(); accept({type: "meta", schema: 3, backend: "host-posix-pipes",
  application: "scalar-v1", unit: "degC", quantity: "enclosure_temperature",
  contract_id: "enclosure-temp-v1", input_source: "application-pipe"}, true);
accept({type: "sample", sequence: 1, time_s: .08, truth: null, input: 22,
  candidate: {value: 22.1, rate_per_s: .2}, output: {value: 22, rate_per_s: .2},
  phase: "idle", source: "baseline", decision_latency_ms: 1}, true);`);
assert.match(shown("backend"), /enclosure temperature.*degC/);
assert.equal(shown("reference-label"), "Sensor input");
assert.equal(evaluate("chartUnit()"), "degC");
assert.equal(evaluate("selectedValue(samples[0])"), 22);
assert.equal(evaluate("candidateValue(samples[0])"), 22.1);
assert.throws(() => evaluate(`accept({type: "sample", sequence: 2, time_s: .16,
  truth: null, input: 22, output: 22}, true);`), /Invalid scalar sample record/);
assert.match(document.getElementById("chart")["aria-label"], /enclosure temperature in degC/);

// Use the same archived drive regression the user can open in the file picker.
evaluate(fs.readFileSync(require("node:path").join(__dirname, "../web/comparison.js"), "utf8"));
const archived = JSON.parse(fs.readFileSync(require("node:path").join(__dirname, "../docs/evidence/field-comparison/axis.json")));
context.report = archived;
evaluate("showComparisonReport(report)");
assert.match(shown("decision-summary"), /First failure · Sequence 20.*application output rejected/);
assert.match(shown("rule-source"), /External dictionary/);
assert.equal(document.getElementById("demo-workspace").hidden, true);
const metric = label => document.getElementById("evidence-metrics").children.find(pair => pair.children[0].textContent === label).children[1].textContent;
assert.equal(metric("Incumbent receipts"), "60 / 60");
context.meta = {type: "meta", schema: 3, application: "native-v1", contract_id: "ego-motion-v1",
  input_size: 21, output_size: 21, backend: "host-posix-pipes", deadline_ms: 65, requested_inputs: 60,
  field_rules: JSON.parse(fs.readFileSync(require("node:path").join(__dirname, "../examples/ego_motion/motion-fields.json")))};
context.sample = {...archived.first_failure, type: "sample", phase: "rejected"};
evaluate('showNativeRecording([meta, sample, {type:"summary", comparison_verdict:"rejected"}])');
assert.match(shown("decision-summary"), /First failure · Sequence 20/);
assert.equal(metric("Independent receipts"), "Not verified");
assert.match(shown("rule-source"), /recorded by the broker/);
const rateRow = document.getElementById("field-rows").children[1];
assert.deepEqual(rateRow.children.map(cell => cell.textContent), ["up_angular_rate (rad/s)", 0.340402, 0.345579, -0.340402, 0.680804, 0.35]);
assert.equal(rateRow.className, "exceeded");
evaluate('showNativeRecording([{...meta, field_rules: undefined}, sample])');
assert.equal(shown("comparison-verdict"), "incomplete");
assert.match(shown("sample-detail"), /Input: 4b1e/);
evaluate('showComparisonReport({...report, verdict:"incomplete", delivery_status:"fail", missing_outputs:1})');
assert.equal(shown("comparison-verdict"), "incomplete");
assert.equal(metric("Broker verdict"), "rejected");
evaluate('showComparisonReport({schema:1, verdict:"incomplete", error:"Missing trace"})');
assert.equal(shown("decision-summary"), "Missing trace");
evaluate("reset()");
assert.equal(document.getElementById("demo-workspace").hidden, false);
