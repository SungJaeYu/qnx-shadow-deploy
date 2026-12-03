#!/usr/bin/env python3
"""Compile a host-side YAML release policy into a broker --config file."""
import argparse
import math
import os
import re
import tempfile
from pathlib import Path

import yaml


class ProfileLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError("duplicate YAML key")
        return result


def keys(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError(f"expected keys {required}, optional {optional}")
    return value


def label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        raise ValueError(f"invalid identifier: {value!r}")
    return value


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"expected integer in [{low}, {high}], got {value!r}")
    return value


def trigger_counts(trigger):
    mode = trigger.get("mode") if isinstance(trigger, dict) else None
    if mode == "immediate":
        keys(trigger, ["mode"])
        return 1, 1
    if mode == "consecutive":
        keys(trigger, ["mode", "count"])
        count = integer(trigger["count"], 1, 64)
        return count, count
    if mode == "rolling_window":
        keys(trigger, ["mode", "window_samples", "min_violations"])
        window = integer(trigger["window_samples"], 1, 64)
        return window, integer(trigger["min_violations"], 1, window)
    raise ValueError(f"unknown trigger mode: {mode!r}")


def field_map(doc, base):
    if base.get("application") == "scalar-v1":
        if "fields" in doc:
            raise ValueError("scalar fields are derived from quantity and unit")
        field = ("f64le", 0, label(base["unit"]))
        quantity = label(base["quantity"])
        return {"input": {quantity: field}, "output": {quantity: field}}
    if base.get("application") != "native-v1":
        raise ValueError("expected a scalar-v1 or native-v1 base profile")
    layouts = keys(doc.get("fields"), ["input", "output"])
    result = {"input": {}, "output": {}}
    widths = {"f64le": 8, "f32le": 4, "u16le": 2, "u8": 1}
    for role, fields in layouts.items():
        if not isinstance(fields, dict):
            raise ValueError(f"expected {role} payload field definitions")
        for name, field in fields.items():
            keys(field, ["type", "offset", "unit"])
            kind = field["type"]
            if kind not in widths:
                raise ValueError(f"unsupported field encoding {kind}")
            offset = integer(field["offset"], 0, 64 - widths[kind])
            result[role][label(name)] = (kind, offset, label(field["unit"]))
    return result


def resolve(path, allowed, fields):
    if not isinstance(path, str):
        raise ValueError("expected a qualified field name")
    role, _, name = path.partition(".")
    layout = fields["input" if role == "input" else "output"]
    if role not in allowed or name not in layout:
        raise ValueError(f"unknown or unsupported field {path!r}")
    return role, layout[name]


def compile_profile(path, output_path=None):
    doc = keys(yaml.load(path.read_text(), Loader=ProfileLoader), ["base_profile", "validation"], ["fields"])
    base_path = path.parent / doc["base_profile"]
    if output_path and output_path.resolve() in (path.resolve(), base_path.resolve()):
        raise ValueError("choose an output file distinct from the YAML and base profile")
    source = base_path.read_text()
    base = {}
    for line in source.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or key in base or key.startswith("validation."):
            raise ValueError(f"invalid or duplicate base setting: {key}")
        base[key] = value.strip()
    fields = field_map(doc, base)
    rules = keys(doc["validation"], ["rules"])["rules"]
    if not isinstance(rules, list) or not 1 <= len(rules) <= 16:
        raise ValueError("expected 1 to 16 validation rules")
    lines = [source.rstrip("\n")]
    names = set()
    for rule in rules:
        keys(rule, ["name", "compare", "violation", "trigger", "action"])
        name = label(rule["name"])
        if name in names:
            raise ValueError(f"duplicate rule {name}")
        names.add(name)
        cmp = keys(rule["compare"], ["actual", "reference", "metric"])
        if cmp["metric"] != "absolute_error":
            raise ValueError("supported comparison metric is absolute_error")
        _, (kind, offset, unit) = resolve(cmp["actual"], ["candidate"], fields)
        role, (ref_kind, ref_offset, ref_unit) = resolve(cmp["reference"], ["input", "baseline"], fields)
        limit = keys(rule["violation"], ["above", "unit"])
        if unit != ref_unit or limit["unit"] != unit:
            raise ValueError(f"unit mismatch for {name}")
        above = limit["above"]
        if type(above) not in (int, float) or not math.isfinite(above) or above < 0:
            raise ValueError(f"expected finite nonnegative limit for {name}")
        window, count = trigger_counts(rule["trigger"])
        action = rule["action"]
        if action not in ("hold_promotion", "reject_candidate", "record_only"):
            raise ValueError(f"unknown action {action!r}")
        lines.append(f"validation.{name}={kind} {offset} {role} {ref_kind} {ref_offset} {above} {window} {count} {action} {unit}")
    output = "\n".join(lines) + "\n"
    if len(output.encode()) > 8192:
        raise ValueError("compiled profile exceeds broker limit of 8192 bytes")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        result = compile_profile(args.policy, args.output)
        with tempfile.NamedTemporaryFile(mode="w", dir=args.output.parent, delete=False) as temp:
            temp.write(result)
        os.replace(temp.name, args.output)
    except (OSError, ValueError, OverflowError, KeyError, TypeError, yaml.YAMLError) as exc:
        parser.exit(2, f"Invalid profile: {exc}\n")


if __name__ == "__main__":
    main()
