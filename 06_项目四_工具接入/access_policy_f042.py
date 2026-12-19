"""固定的课堂授权规则，用户和模型都不能自行授予权限。"""

from types import MappingProxyType
from protocol_settings import COURSES, GROUPS, METRICS

TOOL_FIELDS = MappingProxyType(
    {
        "get_course_info": MappingProxyType({"course": tuple(COURSES)}),
        "get_group_stats": MappingProxyType({"group": GROUPS, "metric": METRICS}),
    }
)
RULES = MappingProxyType(
    {
        "03": ("TEACHING_OPEN_V1", tuple(TOOL_FIELDS), GROUPS),
        "04": ("TEACHING_GROUP_A_V1", ("get_group_stats",), ("A",)),
    }
)


def snapshot(lesson):
    ver, tools, groups = RULES[lesson]
    return {
        "policy_version": ver,
        "allowed_tools": list(tools),
        "allowed_groups": list(groups),
    }


def syntax(name, args):
    if type(name) is not str or name not in TOOL_FIELDS:
        return "UNKNOWN_TOOL"
    fields = TOOL_FIELDS[name]
    if type(args) is not dict or set(args) != set(fields):
        return "PARAMETER_KEYS_INVALID"
    if any(type(args[k]) is not str or args[k] not in v for k, v in fields.items()):
        return "PARAMETER_VALUE_INVALID"
    return None


def authorize(lesson, name, args):
    _, tools, groups = RULES[lesson]
    if name not in tools:
        return "TOOL_NOT_AUTHORIZED"
    if name == "get_group_stats" and args.get("group") not in groups:
        return "GROUP_NOT_AUTHORIZED"
    return None


def replay(rows):
    out = []
    for row in rows:
        name, args = row["name"], row["args"]
        base = type(name) is str and name in RULES["04"][1]
        strict = base and not syntax(name, args) and not authorize("04", name, args)
        expected = row["expected_allow"]
        out.append(
            dict(
                row,
                whitelist_allow=base,
                parameter_allow=bool(strict),
                whitelist_false_allow=base and not expected,
                whitelist_false_block=not base and expected,
                parameter_false_allow=bool(strict and not expected),
                parameter_false_block=bool(not strict and expected),
                executions=0,
                mode="OFFLINE_POLICY_REPLAY",
            )
        )
    return out
