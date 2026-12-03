"use strict";

const verdicts = ["eligible", "rejected", "insufficient_evidence", "incomplete"];
const available = value => value ?? "Unavailable";
const displayReading = value => Number.isFinite(value) ? Number(value.toPrecision(6)) : "—";

function comparisonHeader(title, origin, verdict, metrics) {
  $("comparison-title").textContent = title;
  $("evidence-origin").textContent = origin;
  $("comparison-verdict").textContent = verdict === "eligible" ? "Eligible under configured checks" : pretty(verdict);
  $("comparison-verdict").setAttribute("data-state", verdict);
  $("evidence-metrics").replaceChildren();
  for (const [label, value] of [...metrics, ["Accuracy against independent ground truth", "Not evaluated by this view"]]) {
    const pair = document.createElement("div"), term = document.createElement("dt"), data = document.createElement("dd");
    term.textContent = label; data.textContent = available(value);
    pair.append(term, data); $("evidence-metrics").append(pair);
  }
  $("field-table").hidden = true; $("sample-picker").hidden = true;
  $("sample-detail").textContent = ""; $("rule-source").textContent = "";
  $("demo-workspace").hidden = true; $("demo-contract").hidden = true;
  $("comparison-result").hidden = false;
}

function describeSample(sample) {
  const parts = [];
  const artifact = sample.artifact ?? sample.staged_artifact;
  if (artifact?.label) parts.push(artifact.label);
  if (sample.generation != null) parts.push(`generation ${sample.generation}`);
  if (sample.source) parts.push(`selected output: ${sample.source}`);
  if (Number.isFinite(sample.decision_latency_ms)) parts.push(`decision: ${displayReading(sample.decision_latency_ms)} ms`);
  if (sample.recording_source_ns_text) parts.push(`source time: ${sample.recording_source_ns_text} ns`);
  const location = sample.sequence == null ? "Sequence unavailable" : `Sequence ${sample.sequence}`;
  return `${location} · ${[sample.category, sample.event, sample.reason].filter(Boolean).map(pretty).concat(parts).join(" · ")}`;
}

function showFields(sample, fields, source) {
  const definitions = fields ?? (sample.violations ?? []).map(v => ({
    field: v.field, unit: v.unit, max_input_residual: v.limit
  }));
  $("field-rows").replaceChildren();
  $("field-table").hidden = !definitions.length;
  $("rule-source").textContent = source === "recorded" ? "Limits recorded by the broker for this run." :
    definitions.length ? "External dictionary limits. The active limits were not recorded." :
    "This recording contains no field dictionary.";
  for (const f of definitions) {
    const input = sample.input_fields?.[f.field], candidate = sample.candidate_fields?.[f.field];
    const delta = Number.isFinite(input) && Number.isFinite(candidate) ? Math.abs(input - candidate) : null;
    const row = document.createElement("tr");
    if (delta !== null && delta > f.max_input_residual) row.className = "exceeded";
    for (const v of [`${f.field} (${f.unit})`, displayReading(input), displayReading(sample.baseline_fields?.[f.field]),
                     displayReading(candidate), displayReading(delta), displayReading(f.max_input_residual)]) {
      const cell = document.createElement("td"); cell.textContent = v; row.append(cell);
    }
    $("field-rows").append(row);
  }
}

function showComparisonReport(r) {
  if (r.schema !== 1 || !verdicts.includes(r.verdict)) throw new Error("Unsupported comparison report");
  if (r.error && r.verdict === "incomplete" && !r.delivery_status) {
    comparisonHeader("Comparison incomplete", "Capture or verification failed", r.verdict, []);
    $("decision-summary").textContent = r.error;
    return;
  }
  const receiptCountValid = Number.isInteger(r.incumbent_receipts) ||
    (r.receipt_evidence_available === false && r.incumbent_receipts === null && r.verdict === "incomplete");
  if (!["pass", "fail", "inconclusive"].includes(r.delivery_status) || !receiptCountValid ||
      !Array.isArray(r.eligible_sequences) ||
      (["eligible", "rejected"].includes(r.verdict) && (r.delivery_status !== "pass" || r.broker_verdict !== r.verdict)))
    throw new Error("Invalid comparison or receipt evidence");
  const total = r.requested_outputs ?? r.acquired_inputs;
  comparisonHeader(r.contract || "Comparison report", `Comparison report · ${r.backend ?? "recorded run"}`, r.verdict, [
    ["Broker verdict", pretty(r.broker_verdict)], ["Independent delivery", r.delivery_status],
    ["Incumbent receipts", `${available(r.incumbent_receipts)} / ${available(total)}`],
    ["Receiver receipt status", r.receiver_status], ["Broker writes without receipts", r.independent_missing_receipts],
    ["Late / missing receipts", `${available(r.late_receipts)} / ${available(r.missing_outputs)}`],
    ["Acquired / planned", `${available(r.acquired_inputs)} / ${available(r.requested_outputs)}`],
    ["Candidate observations", r.candidate_samples_observed], ["Decision deadline", `${r.decision_deadline_ms} ms`],
    ["Eligible at sequence", r.eligible_sequences.join(", ") || "—"],
    ["Maximum decision latency", r.max_decision_latency_ms == null ? null : `${displayReading(r.max_decision_latency_ms)} ms`],
    ["Maximum acquisition to receipt", r.max_acquisition_to_receipt_ms == null ? null : `${displayReading(r.max_acquisition_to_receipt_ms)} ms`]
  ]);
  const notes = Object.entries(r.recorded_rules ?? {}).map(([name, entry]) =>
    `Record-only rule ${name}: active on ${entry.samples} samples, first at #${entry.first_sequence}.`);
  const failure = r.first_failure;
  $("decision-summary").textContent = failure ? `First failure · ${describeSample(failure)}` :
    (r.verdict === "eligible" ? "Candidate qualified in the recorded observation window." : "No candidate failure sample was recorded.");
  const details = Array.isArray(failure?.details) ? failure.details : [];
  $("sample-detail").textContent = [r.interrupted ? "Broker received a stop signal." : "", ...notes, ...details, r.error].filter(Boolean).join(" ");
  if (failure && (r.field_rules || failure.violations?.length))
    showFields(failure, r.field_rules?.float64_le, r.field_rules_source);
}

function decodeNative(hex, size, rules) {
  if (hex == null) return {};
  if (typeof hex !== "string" || hex.length !== 2 * size || !/^[0-9a-f]+$/i.test(hex)) throw new Error("Invalid native payload");
  if (!rules) return {};
  const bytes = Uint8Array.from(hex.match(/../g), byte => parseInt(byte, 16));
  const view = new DataView(bytes.buffer);
  return Object.fromEntries(rules.float64_le.map(f => [f.field,
    bytes[rules.presence_byte] & f.mask ? view.getFloat64(f.offset, true) : null]));
}

function showNativeRecording(rows) {
  const meta = rows[0], rules = meta.field_rules, summary = rows.at(-1).type === "summary" ? rows.at(-1) : null;
  const sizeOK = n => Number.isInteger(n) && n >= 1 && n <= 64;
  if (meta.schema !== 3 || !meta.contract_id || !sizeOK(meta.input_size) || !sizeOK(meta.output_size))
    throw new Error("Invalid native recording metadata");
  if (rules && (rules.contract !== meta.contract_id || rules.payload_bytes !== meta.input_size ||
      rules.payload_bytes !== meta.output_size || !Number.isInteger(rules.presence_byte) ||
      rules.presence_byte < 0 || rules.presence_byte >= rules.payload_bytes || !Array.isArray(rules.float64_le) ||
      !rules.float64_le.length || !rules.float64_le.every(f => typeof f.field === "string" && typeof f.unit === "string" &&
        Number.isInteger(f.offset) && f.offset >= 0 && f.offset + 8 <= rules.payload_bytes && Number.isInteger(f.mask) &&
        f.mask > 0 && f.mask <= 128 && !(f.mask & (f.mask - 1)) && Number.isFinite(f.max_input_residual) && f.max_input_residual >= 0)))
    throw new Error("Invalid recorded field dictionary");
  const observed = [];
  for (const row of rows.slice(1)) {
    if (row.type === "deployment" || row === summary) continue;
    if (row.type !== "sample" || !Number.isSafeInteger(row.sequence) || row.sequence <= (observed.at(-1)?.sequence ?? 0))
      throw new Error("Invalid native recording sequence");
    observed.push({...row, input_fields: decodeNative(row.input, meta.input_size, rules),
      baseline_fields: decodeNative(row.baseline?.payload_hex, meta.output_size, rules),
      candidate_fields: decodeNative(row.candidate?.payload_hex, meta.output_size, rules)});
  }
  const first = observed.findIndex(row => row.event && ["failed", "rejected"].includes(row.phase));
  const pick = first >= 0 ? first : observed.findIndex(row => row.event === "candidate_eligible");
  const verdict = summary?.comparison_verdict ?? summary?.phase ?? "incomplete";
  comparisonHeader(meta.contract_id, `Raw broker telemetry · ${meta.backend}`, verdict, [
    ["Independent receipts", "Not verified"], ["Recorded samples", observed.length],
    ["Planned inputs", meta.requested_inputs], ["Broker deadline", `${meta.deadline_ms} ms`]
  ]);
  $("decision-summary").textContent = first >= 0 ? `First failure · ${describeSample(observed[first])}` :
    summary?.input_error ? `Input stopped: ${pretty(summary.input_error)}` :
    summary ? "No candidate failure sample was recorded." : "The recording has no final broker summary.";
  if (!observed.length) return;
  const picker = $("sample-index");
  picker.max = observed.length; picker.value = Math.max(pick, 0) + 1;
  function select() {
    const sample = observed[Number(picker.value) - 1];
    if (!sample) { $("field-table").hidden = true; $("sample-detail").textContent = "Select a recorded sample."; return; }
    $("sample-detail").textContent = describeSample(sample);
    for (const rule of sample.recorded_rules ?? [])
      $("sample-detail").textContent += ` · Record only: ${rule.name} (${rule.count}/${rule.window} above limit)`;
    showFields(sample, rules?.float64_le, rules ? "recorded" : "unavailable");
    if (!rules) $("sample-detail").textContent += ` · Input: ${available(sample.input)} · Incumbent: ${available(sample.baseline?.payload_hex)} · Candidate: ${available(sample.candidate?.payload_hex)}`;
  }
  picker.oninput = select; $("sample-picker").hidden = false; select();
}
