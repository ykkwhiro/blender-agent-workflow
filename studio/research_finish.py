"""Describe a specialist's finish payload without generating their declaration."""

FIELD = "research_dependency_attestation"


def declaration(subject, contract):
    """A presented ID belongs to exactly one list. Legacy replies omit the title list."""
    materials = contract["materials"]
    title_ids = sorted(set(contract["presented"]) - set(materials["required"]), key=int)

    def includes(field, number):
        return {"required": [field], "properties": {field: {"contains": {"const": number}}}}

    checks = [includes("consulted_issues", subject)]
    for number in contract["presented"]:
        read = includes("consulted_issues", number)
        if number in title_ids:
            checks.append({"oneOf": [read, includes("title_only_issues", number)]})
        else:
            checks.append(read)
    return {
        "type": "object",
        "description": (
            "Optional personal declaration. Include the subject, all actual Issue lookups and "
            "citations in consulted_issues. Classify each presented ID exactly once. Include "
            "title_only_issues even when empty for the new format. Never infer usage from ranking. "
            "If unsure, omit the whole declaration. Legacy replies without the title list must "
            "include every presented ID in consulted_issues."
        ),
        "additionalProperties": False,
        "required": ["sha256", "consulted_issues", "complete"],
        "properties": {
            "sha256": {"const": contract["sha256"]},
            "consulted_issues": {"type": "array", "uniqueItems": True,
                                 "items": {"enum": list(contract["dependencies"])}},
            "title_only_issues": {"type": "array", "uniqueItems": True,
                                  "items": {"enum": title_ids} if title_ids else False},
            "complete": {"const": True, "description": "Affirm only after accounting for every input."},
        },
        "allOf": checks,
    }


def template(job, contract):
    """The schema covers the role payload, excluding host identity and callback envelopes."""
    if job["role"] != "research" or "materials" not in contract:
        return {}
    text = {"type": "string", "pattern": r"\S", "maxLength": 4096}
    names = {"type": "array", "minItems": 1, "items": {"type": "string"}}
    approved = "different" if "comparison" in job else "ready"
    fields = {
        "verdict": {"enum": [approved, "hold"]},
        "reason": text, "method": text, "reference": text, "scope": names,
        FIELD: declaration(job["issue"], contract),
    }
    if "comparison" in job:
        fields["comparison"] = {"const": job["comparison"]}
    if "operation_types" in job["finish_fields"]:
        fields["operation_types"] = names
    return {
        "optional_finish_fields": [FIELD],
        "finish_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": fields,
            "required": sorted(set(fields) & {"comparison", "verdict", "reason"}),
            "if": {"properties": {"verdict": {"const": approved}}},
            "then": {"required": list(job["finish_fields"])},
        },
    }
