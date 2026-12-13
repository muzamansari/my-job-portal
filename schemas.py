"""JSON schemas shared by both AI agents, and a strict validator for model answers.

Neither provider's structured output supports numeric ranges, so ranges are checked here.
Nothing a model returns is saved before it passes `validate`."""

STRING = {"type": "string"}
INTEGER = {"type": "integer"}
BOOLEAN = {"type": "boolean"}
STRINGS = {"type": "array", "items": STRING}
NULLABLE_INTEGER = {"anyOf": [INTEGER, {"type": "null"}]}


def obj(properties):
    """An object where every key is required and no extra keys are allowed (both providers need this)."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def enum(*values):
    return {"type": "string", "enum": list(values)}


def array(items):
    return {"type": "array", "items": items}


CONFIDENCE = enum("low", "medium", "high")
SCORE_KEYS = ("fit_score", "skill_match", "experience_match", "education_match", "keyword_match",
              "ats_keyword_score", "requirement_coverage_score", "seniority_match_score", "interview_chance")
NULLABLE_SCORE_KEYS = ("ats_readability_score",)


class SchemaError(ValueError):
    """The model's JSON does not match the schema."""


def validate(schema, value, path="$"):
    """Check `value` against the subset of JSON Schema used in this app. Raises SchemaError."""
    if "anyOf" in schema:
        errors = []
        for option in schema["anyOf"]:
            try:
                validate(option, value, path)
                return
            except SchemaError as error:
                errors.append(str(error))
        raise SchemaError(f"{path}: matches none of the allowed types ({'; '.join(errors)})")
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise SchemaError(f"{path}: expected an object")
        properties = schema.get("properties", {})
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            raise SchemaError(f"{path}: missing {', '.join(missing)}")
        if schema.get("additionalProperties") is False:
            extra = [key for key in value if key not in properties]
            if extra:
                raise SchemaError(f"{path}: unexpected {', '.join(extra)}")
        for key, sub in properties.items():
            if key in value:
                validate(sub, value[key], f"{path}.{key}")
    elif kind == "array":
        if not isinstance(value, list):
            raise SchemaError(f"{path}: expected a list")
        for i, item in enumerate(value):
            validate(schema["items"], item, f"{path}[{i}]")
    elif kind == "string":
        if not isinstance(value, str):
            raise SchemaError(f"{path}: expected text")
        if "enum" in schema and value not in schema["enum"]:
            raise SchemaError(f"{path}: '{value}' is not one of {schema['enum']}")
    elif kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SchemaError(f"{path}: expected a whole number")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise SchemaError(f"{path}: expected true or false")
    elif kind == "null":
        if value is not None:
            raise SchemaError(f"{path}: expected null")


def check_scores(data, keys=SCORE_KEYS, nullable=NULLABLE_SCORE_KEYS):
    """Scores must be 0-100. Out-of-range values are an error, not silently fixed."""
    for key in keys:
        if key in data and not 0 <= data[key] <= 100:
            raise SchemaError(f"$.{key}: {data[key]} is outside 0-100")
    for key in nullable:
        if key in data and data[key] is not None and not 0 <= data[key] <= 100:
            raise SchemaError(f"$.{key}: {data[key]} is outside 0-100")


def clamp_scores(data, keys=SCORE_KEYS, nullable=NULLABLE_SCORE_KEYS):
    """Claude's analysis kept its original behaviour: clamp to 0-100 (older tests rely on it)."""
    for key in keys:
        if key in data and data[key] is not None:  # None = not assessed (older records); never turn it into 0
            data[key] = max(0, min(100, int(data[key])))
    for key in nullable:
        if key in data and data[key] is not None:
            data[key] = max(0, min(100, int(data[key])))
    return data


def chance_label(value):
    return "Strong" if value >= 70 else "Good" if value >= 50 else "Moderate" if value >= 25 else "Low"
