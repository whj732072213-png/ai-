from app.models import ApiSpec


def _type_matches(expected, value) -> bool:
    if expected is None:
        return True
    types = expected if isinstance(expected, list) else [expected]
    for item in types:
        if item == "null" and value is None:
            return True
        if item == "string" and isinstance(value, str):
            return True
        if item == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if item == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
        if item == "boolean" and isinstance(value, bool):
            return True
        if item == "array" and isinstance(value, list):
            return True
        if item == "object" and isinstance(value, dict):
            return True
    return False


def _classify_value(schema: dict, value, classes: set) -> None:
    schema = schema or {}
    if value is None:
        if not (schema.get("nullable") or "null" in (schema.get("type") or [])):
            classes.add("null")
        return
    expected = schema.get("type")
    if expected and not _type_matches(expected, value):
        classes.add("type")
        return
    enum = schema.get("enum")
    if enum and value not in enum:
        classes.add("enum")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            classes.add("range")
        if "maximum" in schema and value > schema["maximum"]:
            classes.add("range")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            classes.add("length")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            classes.add("length")


def _classify_object(schema: dict, value, classes: set, depth: int = 0) -> None:
    if depth > 3:
        return
    schema = schema or {}
    if value is None:
        if schema.get("required") or schema.get("properties"):
            classes.add("missing")
        return
    if not isinstance(value, dict):
        classes.add("type")
        return
    for required in schema.get("required") or []:
        if required not in value:
            classes.add("missing")
    properties = schema.get("properties") or {}
    for name, prop in properties.items():
        if name in value:
            if (prop or {}).get("properties"):
                _classify_object(prop, value[name], classes, depth + 1)
            else:
                _classify_value(prop, value[name], classes)
    for name in value.keys():
        if name not in properties:
            classes.add("extra")


def classify_request(api: ApiSpec, request: dict) -> str:
    classes: set[str] = set()
    request = request or {}
    body_schema = (api.request_body_schema or {}).get("schema") or {}
    if body_schema:
        _classify_object(body_schema, request.get("body"), classes)

    query = request.get("query") or {}
    headers = request.get("headers") or {}
    header_lower = {str(key).lower() for key in headers}
    for key, meta in (api.params_schema or {}).items():
        location, _, name = key.partition(".")
        schema = meta.get("schema") or {}
        if location == "query":
            if meta.get("required") and name not in query:
                classes.add("missing")
            elif name in query:
                _classify_value(schema, query[name], classes)
        elif location == "header":
            if meta.get("required") and name.lower() not in header_lower:
                classes.add("missing")
            elif name.lower() in header_lower:
                value = headers.get(name)
                if value is None:
                    for header_key, header_value in headers.items():
                        if str(header_key).lower() == name.lower():
                            value = header_value
                            break
                _classify_value(schema, value, classes)
        elif location == "path":
            if "path_template" not in request and "path_params" not in request:
                continue
            params = request.get("path_params") or {}
            if name not in params:
                classes.add("missing_path")
            else:
                meta_value = params[name]
                value = meta_value.get("value") if isinstance(meta_value, dict) else meta_value
                _classify_value(schema, value, classes)

    if not classes:
        classes.add("valid")
    return ",".join(sorted(classes))
