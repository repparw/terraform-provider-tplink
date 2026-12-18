"""Translate the provider's attrs models to Pyvider attributes."""
from types import UnionType
from typing import Literal, Union, get_args, get_origin

from attrs import NOTHING, field, fields, fields_dict
from pyvider.schema import a_bool, a_num, a_obj, a_set, a_str


def option(description, *, default=NOTHING, sensitive=False, replace=False,
           wire=None, ignore_case=False, kw_only=False):
    return field(default=default, kw_only=kw_only, metadata={
        "description": description, "sensitive": sensitive, "replace": replace,
        "wire": wire, "ignore_case": ignore_case,
    })


def value_type(attribute):
    typ = attribute.type
    if get_origin(typ) in (UnionType, Union):
        typ, = (item for item in get_args(typ) if item is not type(None))
    return typ


def choices(attribute):
    typ = value_type(attribute)
    return get_args(typ) if get_origin(typ) is Literal else ()


def choice_errors(config):
    errors = []
    for attr in fields(type(config)):
        allowed = choices(attr)
        value = getattr(config, attr.name)
        if not allowed or value is None:
            continue
        if attr.metadata["ignore_case"]:
            value = value.upper()
        if value not in allowed:
            errors.append(f"{attr.name} must be one of {', '.join(allowed)}")
    return errors


def attribute(attr, **flags):
    typ = value_type(attr)
    description = attr.metadata["description"]
    if allowed := choices(attr):
        description += f" Allowed values are {', '.join(allowed)}."
        if attr.metadata["ignore_case"]:
            description += " Values are case-insensitive."
        typ = str
    if get_origin(typ) is list:
        row, = get_args(typ)
        nested = {f.name: attribute(f) for f in fields(row)}
        return a_set(a_obj(nested), description=description, **flags)
    if flags.get("requires_replace"):
        description += " Changing this value requires replacement."
    if "default" in flags:
        default = flags["default"]
        description += f" Defaults to {str(default).lower() if isinstance(default, bool) else default}."
    factory = {str: a_str, bool: a_bool, int: a_num, float: a_num}[typ]
    return factory(description=description, **flags)


def attributes(model, inputs, *, resource=False):
    """Only input fields are configurable. Resource omissions retain live values."""
    config = fields_dict(inputs)
    result = {}
    for attr in fields(model):
        if attr.name not in config:
            result[attr.name] = attribute(attr, computed=True)
            continue
        flags = {"sensitive": attr.metadata["sensitive"],
                 "requires_replace": resource and attr.metadata["replace"]}
        if attr.default is NOTHING:
            flags["required"] = True
        else:
            flags["optional"] = True
            if resource:
                flags["computed"] = True
            if attr.default is not None:
                flags["default"] = attr.default
        result[attr.name] = attribute(attr, **flags)
    return result
