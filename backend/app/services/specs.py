import json


def dump_specs(fields):
    return json.dumps(fields, ensure_ascii=False)


def load_specs(raw):
    try:
        fields = json.loads(raw or '{}')
    except ValueError:
        return {}
    if not isinstance(fields, dict):
        return {}
    return {key: str(value) for key, value in fields.items() if value is not None}
