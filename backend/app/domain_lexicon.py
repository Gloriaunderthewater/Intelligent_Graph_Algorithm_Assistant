TRAFFIC_LEXICON = {
    "domain_terms": [
        "交通",
        "路网",
        "道路",
        "路线",
        "路径",
        "城市道路",
        "通勤",
        "收费路",
    ],
    "intents": {
        "delete_node": ["删除节点", "删除点"],
        "delete_edge": ["删除边"],
        "shortest_path": ["最短", "最快", "最省", "路径", "路线"],
        "path_enumeration": ["几种路径", "所有路径", "全部路径", "路径有哪些", "路径有多少", "几条路径"],
        "bridge_detection": ["桥检测", "关键路", "断掉影响", "最关键", "关键道路", "哪条路断了", "影响最大的路"],
        "articulation_points": ["割点", "关键路口", "哪个路口拆了", "路口拆了", "孤立路口"],
        "connected_components": ["连通分量", "孤立的城市群", "孤立城市群", "是否全连通", "是否连通", "子网络"],
        "bridge_impact": ["桥影响", "桥影响评估", "断开后将有", "影响最大的路段"],
        "reachability": ["可达", "能到哪些", "可到达", "到达", "出发"],
        "all_pairs": ["两两", "任意两点", "任意两个", "任意两个之间", "全对", "全部节点对"],
        "build_graph": ["生成", "建图", "构建"],
    },
}

GENERAL_LEXICON = {
    "intents": {
        "graph_analysis": ["分析", "概览", "统计"],
        "generate_ba": ["无标度", "BA"],
        "generate_ws": ["小世界", "WS"],
        "generate_bipartite": ["二分图", "bipartite"],
        "generate_grid": ["网格", "矩阵图"],
        "generate_complete": ["完全图", "clique"],
        "generate_cycle": ["环形图", "环图"],
        "generate_star": ["星型图", "星形图"],
        "generate_tree": ["树图", "随机树"],
        "generate_random": ["随机", "节点"],
        "key_node": ["关键节点", "最短路径最多", "中心性", "pagerank", "特征向量", "接近中心性", "度中心性"],
        "delete_shortest_path": ["删除最短路径", "删除路径上的节点", "移除最短路径"],
        "set_edge_weight": ["设置边", "修改边", "边权重", "权重为", "距离为", "时间为", "费用为"],
    }
}


def contains_any(text: str, terms: list[str]) -> bool:
    return any(term in text for term in terms)


def detect_traffic_intent(command: str) -> str:
    clean = (command or "").strip()
    if not clean:
        return "none"
    intents = TRAFFIC_LEXICON["intents"]
    if contains_any(clean, intents["delete_edge"]):
        return "delete_edge"
    if contains_any(clean, intents["delete_node"]) and "边" not in clean:
        return "delete_node"
    if ("从" in clean and ("到" in clean or "至" in clean or "->" in clean or "→" in clean)) and contains_any(clean, intents["path_enumeration"]):
        return "path_enumeration"
    if ("到" in clean or "至" in clean or "->" in clean or "→" in clean) and contains_any(clean, intents["shortest_path"]):
        return "shortest_path"
    if contains_any(clean, intents["bridge_impact"]):
        return "bridge_impact"
    if contains_any(clean, intents["articulation_points"]):
        return "articulation_points"
    if contains_any(clean, intents["connected_components"]):
        return "connected_components"
    if contains_any(clean, intents["bridge_detection"]):
        return "bridge_detection"
    if contains_any(clean, intents["reachability"]) and ("出发" in clean or "到达" in clean or "可达" in clean):
        return "reachability"
    if contains_any(clean, intents["all_pairs"]):
        return "all_pairs"
    if contains_any(clean, TRAFFIC_LEXICON["domain_terms"]) and contains_any(clean, intents["build_graph"]) and "节点" in clean:
        return "build_graph"
    return "none"


def detect_general_intent(command: str) -> str:
    clean = (command or "").strip()
    if not clean:
        return "none"
    intents = GENERAL_LEXICON["intents"]
    if "删除" in clean and "最短路径" in clean and ("节点" in clean or "路径上" in clean):
        return "delete_shortest_path"
    if "边" in clean and contains_any(clean, intents["set_edge_weight"]):
        return "set_edge_weight"
    if contains_any(clean, intents["key_node"]):
        return "key_node"
    if contains_any(clean, intents["graph_analysis"]):
        return "graph_analysis"
    if contains_any(clean, intents["generate_ba"]):
        return "generate_ba"
    if contains_any(clean, intents["generate_ws"]):
        return "generate_ws"
    if contains_any(clean, intents["generate_bipartite"]):
        return "generate_bipartite"
    if contains_any(clean, intents["generate_grid"]):
        return "generate_grid"
    if contains_any(clean, intents["generate_complete"]):
        return "generate_complete"
    if contains_any(clean, intents["generate_cycle"]):
        return "generate_cycle"
    if contains_any(clean, intents["generate_star"]):
        return "generate_star"
    if contains_any(clean, intents["generate_tree"]):
        return "generate_tree"
    if contains_any(clean, intents["generate_random"]):
        return "generate_random"
    return "none"


def is_explanation_query(command: str) -> bool:
    clean = (command or "").strip()
    if not clean:
        return False
    explanation_markers = [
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
    ]
    return any(marker in clean for marker in explanation_markers)


def should_rule_first_by_lexicon(command: str) -> bool:
    if is_explanation_query(command):
        return False
    traffic_intent = detect_traffic_intent(command)
    if traffic_intent in {
        "delete_node",
        "delete_edge",
        "shortest_path",
        "path_enumeration",
        "bridge_detection",
        "bridge_impact",
        "articulation_points",
        "connected_components",
        "reachability",
        "all_pairs",
        "build_graph",
    }:
        return True
    general_intent = detect_general_intent(command)
    if general_intent != "none":
        return True
    return False
