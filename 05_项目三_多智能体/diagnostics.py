"""只把白名单原因和固定的处理建议交给学生。"""

import re

CARDS = {
    "AUTH-401": (
        "Key 未通过验证，可能复制不全、选错国际站、类型不对或已停用。",
        "核对北京站普通 sk- Key 后重新配置。",
    ),
    "PERM-403": (
        "账号暂无模型或空间权限，可能未开通或受 IP、权限限制。",
        "到控制台查开通和授权，或做离线练习。",
    ),
    "FREE-QUOTA-403": (
        "该型号免费额度用完，且开启了用完即停。",
        "到控制台查看额度和计费，或做离线练习。",
    ),
    "ARREARAGE": (
        "平台提示欠费或余额不足，已暂停。",
        "到控制台核对账单余额，别盲买包月。也可先离线练习。",
    ),
    "RATE-429": ("请求较密集，通道仍拥挤。", "稍后再试，避免多窗口共用同一把 Key。"),
    "429-UNKNOWN": (
        "平台返回受限（429），原因无法自动细分。",
        "查控制台状态或先离线练习。",
    ),
    "PATH-404": ("平台不支持这个路径。", "请查看课程更新说明，或先离线练习。"),
    "MODEL-404": ("预置模型不可用或已调整。", "查模型权限和课程更新说明。"),
    "SCHEMA-INCOMPAT": (
        "严格格式协议与平台不兼容，已暂停。",
        "查看课程更新说明，求助只提供参考码，或先离线练习。",
    ),
    "CONTENT-FILTER": (
        "文本触发内容安全审核，未放行。",
        "换常规虚构材料，勿原样重发。",
    ),
    "NET-CONNECT": ("暂连不上，尚未提交。", "检查网络或换网，也可先离线练习。"),
    "NET-TLS": (
        "证书或安全连接异常，已停止连接以保护 Key。",
        "检查系统时间或换网，切勿关证书校验。",
    ),
    "NET-PORTAL": (
        "检出校园网认证、代理拦截或跳转，已停止连接以保护 Key。",
        "先登录校园网或换网，切勿关证书校验。",
    ),
    "UPSTREAM-5XX": (
        "平台异常，未收完整结果，可能已扣费，未自动重发。",
        "先查控制台用量再决定是否重试，或先离线。",
    ),
    "POST-UNCERTAIN": (
        "未收完整结果，可能已扣费，未自动重发。",
        "先查控制台用量再决定是否重试，或先离线。",
    ),
    "GUARD-LEN": ("材料为空或超过长度限制。", "按本课要求精简后再试。"),
    "GUARD-RUN": ("本次已达 6 次。", "核对用量后再开新一轮。"),
    "GUARD-DAILY": ("今日已达 120 次。", "次日恢复，离线练习和人工审核照常。"),
    "GUARD-DB": (
        "用量账本不可用，联网已暂停。",
        "检查目录权限、磁盘或恢复可信账本，别清零重试。",
    ),
    "DEADLINE": ("超过等待时限，已停止。", "请先查用量，稍后再试或离线练习。"),
    "UNKNOWN": ("遇到无法归类异常，已暂停。", "记下参考码、查控制台或先离线练习。"),
}
for suffix, reason in {
    "LENGTH": "回答截断",
    "EMPTY": "空答",
    "JSON": "格式错误",
    "DUPLICATE": "字段或编号重复",
    "MISSING": "缺项或字段不合要求",
    "QUOTE": "引文不符",
    "TOOL": "意外工具调用",
    "REASONING": "意外返回思考内容",
    "USAGE": "用量数据异常",
    "FINISH": "回答未正常结束",
}.items():
    CARDS["OUTPUT-" + suffix] = (
        reason + "，本步未通过校验。",
        "请检查并精简输入后再试。",
    )


class Notice(ValueError):
    """只允许传入程序自编的中文提示。"""


class Failure(Notice):
    def __init__(self, kind, detail=None):
        self.kind = kind if kind in CARDS else "UNKNOWN"
        self.code = "ERR-" + self.kind
        reason, action = CARDS[self.kind]
        if detail and self.kind == "GUARD-DAILY":
            action = "重新运行时可再确认，或先做离线练习。"
        super().__init__(f"{detail or reason} {action} 参考码 {self.code}")


SUBCODES = {
    "InvalidApiKey": "AUTH-401",
    "invalid_api_key": "AUTH-401",
    "AccessDenied": "PERM-403",
    "access_denied": "PERM-403",
    "AllocationQuota.FreeTierOnly": "FREE-QUOTA-403",
    "Arrearage": "ARREARAGE",
    "ModelNotFound": "MODEL-404",
    "NotFound": "MODEL-404",
    "DataInspectionFailed": "CONTENT-FILTER",
    "data_inspection_failed": "CONTENT-FILTER",
    "content_filter": "CONTENT-FILTER",
}
RATES = {"Throttling.RateQuota", "Throttling.Concurrent", "Throttling.RateLimit"}


def classify(status, data, stage="chat", portal=False):
    """仅接受固定供应商的 Chat/验证响应。原始错误正文不离开此层。"""
    if stage not in ("chat", "probe", "list"):
        return "UNKNOWN"
    if 300 <= status < 400 or (status == 200 and portal):
        return "NET-PORTAL"
    error = data.get("error", data) if isinstance(data, dict) else {}
    if not isinstance(error, dict):
        error = {}
    code = error.get("code")
    if not isinstance(code, str):
        code = ""
    if code in SUBCODES:
        if stage == "list" and code == "NotFound":
            return "PATH-404"
        return SUBCODES[code]
    if status == 429:
        return "RATE-429" if code in RATES else "429-UNKNOWN"
    if status == 401:
        return "AUTH-401"
    if status == 402:
        return "ARREARAGE"
    if status == 404:
        return (
            "PATH-404"
            if stage == "list" or code in ("PathNotFound", "InvalidURL")
            else "MODEL-404"
        )
    if 500 <= status < 600:
        return "UPSTREAM-5XX"
    if status in (400, 422):
        message = error.get("message")
        if isinstance(message, str) and re.search(
            r"\b(response_format|json_schema|strict)\b", message, re.I
        ):
            return "SCHEMA-INCOMPAT"
        if error.get("param") == "response_format":
            return "SCHEMA-INCOMPAT"
    if status != 200 or (isinstance(data, dict) and "error" in data):
        return "UNKNOWN"
    return None
