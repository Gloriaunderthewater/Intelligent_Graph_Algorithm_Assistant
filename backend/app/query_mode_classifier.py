from typing import Literal

QueryMode = Literal["execute", "explain", "mixed"]


def classify_query_mode(command: str) -> QueryMode:
    clean = (command or "").strip()
    if not clean:
        return "execute"
    explain_markers = [
        "你是如何",
        "你是怎么",
        "根据什么",
        "依据什么",
        "为什么",
        "原理",
        "如何判断",
        "怎么判断",
        "请解释",
        "解释一下",
        "判定依据",
        "思路",
        "解释原因",
        "说明原因",
        "哪种方法",
        "比较合适",
        "更合适",
        "怎么选",
        "应该用什么",
        "讲解",
        "讲一下",
        "介绍一下",
        "说明一下",
    ]
    execute_markers = [
        "删除",
        "生成",
        "构建",
        "建图",
        "最短路径",
        "最快",
        "最省",
        "可达",
        "桥检测",
        "关键节点",
        "路径",
        "路线",
    ]
    has_explain = any(marker in clean for marker in explain_markers)
    has_execute = any(marker in clean for marker in execute_markers)
    explain_prefixes = ["你是如何", "你是怎么", "为什么", "根据什么", "依据什么", "请解释", "解释一下"]
    if any(clean.startswith(prefix) for prefix in explain_prefixes):
        return "explain"
    mixed_markers = ["并解释", "并说明", "然后解释", "再解释", "并给出原因", "并说明原因"]
    if any(marker in clean for marker in mixed_markers):
        return "mixed"
    if ("吗" in clean or "呢" in clean or "?" in clean or "？" in clean) and any(
        marker in clean
        for marker in ["方法", "算法", "思路", "原理", "比较合适", "怎么选", "为什么"]
    ):
        return "explain"
    if any(marker in clean for marker in ["讲解", "讲一下", "介绍一下", "说明一下"]):
        return "explain"
    if has_explain and has_execute:
        return "mixed"
    if has_explain:
        return "explain"
    return "execute"
