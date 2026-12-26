"""测试用 JSON Schema 子集校验器（零第三方依赖，和 M1 同款）。"""
from __future__ import annotations


def _type_ok(value, type_name):
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "null":
        return value is None
    return True


def _json_eq(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_eq(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_json_eq(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def validate(instance, schema):
    errors = []
    if "const" in schema and not _json_eq(instance, schema["const"]):
        errors.append(f"const mismatch: {instance!r} != {schema['const']!r}")
    if "enum" in schema and not any(_json_eq(instance, item) for item in schema["enum"]):
        errors.append(f"enum mismatch: {instance!r}")
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(instance, item) for item in types):
            errors.append(f"type mismatch: {instance!r} not in {types}")
            return errors
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"missing required: {key}")
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate(value, properties[key]))
            elif additional is False:
                errors.append(f"additional property: {key}")
            elif isinstance(additional, dict):
                errors.extend(validate(value, additional))
        if "maxProperties" in schema and len(instance) > schema["maxProperties"]:
            errors.append("too many properties")
    if isinstance(instance, list):
        if "items" in schema:
            for item in instance:
                errors.extend(validate(item, schema["items"]))
        if schema.get("uniqueItems"):
            for i in range(len(instance)):
                for j in range(i + 1, len(instance)):
                    if _json_eq(instance[i], instance[j]):
                        errors.append("duplicate items")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append("string too short")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append("string too long")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append("number below minimum")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append("number above maximum")
    if "oneOf" in schema:
        matches = 0
        for branch in schema["oneOf"]:
            if not validate(instance, branch):
                matches += 1
        if matches != 1:
            errors.append(f"oneOf matched {matches} branches")
    return errors
