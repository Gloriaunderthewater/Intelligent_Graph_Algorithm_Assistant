from typing import Any

import networkx as nx


def _node_name(graph: nx.Graph, node_id: str) -> str:
    attrs = graph.nodes.get(node_id, {})
    label = str(attrs.get("label") or "").strip()
    return label or str(node_id)


def _edge_metric_snapshot(attrs: dict[str, Any]) -> dict[str, Any]:
    style = attrs.get("style") or {}
    return {
        "weight": attrs.get("weight"),
        "distance": attrs.get("distance", style.get("distance")),
        "time": attrs.get("time", style.get("time")),
        "cost": attrs.get("cost", style.get("cost")),
        "toll": attrs.get("toll", style.get("toll")),
    }


def _edge_key(graph: nx.Graph, source: str, target: str) -> tuple[str, str]:
    if graph.is_directed():
        return source, target
    return tuple(sorted([source, target]))


def _to_num(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
        if parsed != parsed:
            return default
        return parsed
    except Exception:
        return default


def _metric_delta(old_value: Any, new_value: Any, better: str, epsilon: float = 1e-9) -> tuple[str, str]:
    old_num = _to_num(old_value)
    new_num = _to_num(new_value)
    delta = new_num - old_num
    if abs(delta) <= epsilon:
        return "neutral", "blue"
    if better == "higher":
        return ("better", "green") if delta > 0 else ("worse", "red")
    if better == "lower":
        return ("better", "green") if delta < 0 else ("worse", "red")
    return "neutral", "blue"


def _largest_component_view(graph: nx.Graph) -> nx.Graph:
    if graph.number_of_nodes() == 0:
        return graph.copy()
    undirected = graph.to_undirected() if graph.is_directed() else graph
    components = list(nx.connected_components(undirected))
    if not components:
        return undirected.copy()
    largest = max(components, key=len)
    return undirected.subgraph(largest).copy()


def _structure_metrics(graph: nx.Graph) -> dict[str, Any]:
    node_count = graph.number_of_nodes()
    edge_count = graph.number_of_edges()
    density = nx.density(graph) if node_count > 1 else 0.0
    degrees = dict(graph.degree())
    avg_degree = sum(degrees.values()) / node_count if node_count > 0 else 0.0
    if degrees:
        max_node_id = max(degrees, key=lambda item: degrees[item])
        max_node = _node_name(graph, str(max_node_id))
    else:
        max_node = "无"
    isolated_count = len(list(nx.isolates(graph))) if node_count > 0 else 0
    return {
        "nodeCount": node_count,
        "edgeCount": edge_count,
        "density": round(density, 4),
        "avgDegree": round(avg_degree, 4),
        "maxDegreeNode": max_node,
        "isolatedCount": isolated_count,
    }


def _connectivity_metrics(graph: nx.Graph) -> dict[str, Any]:
    node_count = graph.number_of_nodes()
    if node_count == 0:
        return {
            "fullyConnected": True,
            "sccCount": 0,
            "bridgeCount": 0,
            "articulationCount": 0,
        }
    if graph.is_directed():
        fully_connected = nx.is_strongly_connected(graph)
        scc_count = nx.number_strongly_connected_components(graph)
        undirected = graph.to_undirected()
    else:
        fully_connected = nx.is_connected(graph)
        scc_count = nx.number_connected_components(graph)
        undirected = graph
    bridge_count = len(list(nx.bridges(undirected))) if undirected.number_of_nodes() > 1 else 0
    articulation_count = len(list(nx.articulation_points(undirected))) if undirected.number_of_nodes() > 2 else 0
    return {
        "fullyConnected": bool(fully_connected),
        "sccCount": int(scc_count),
        "bridgeCount": int(bridge_count),
        "articulationCount": int(articulation_count),
    }


def _path_metrics(graph: nx.Graph) -> dict[str, Any]:
    sub = _largest_component_view(graph)
    node_count = sub.number_of_nodes()
    if node_count <= 1:
        return {
            "avgShortestPath": 0.0,
            "diameter": 0,
            "radius": 0,
            "globalEfficiency": 0.0,
        }
    avg_shortest = nx.average_shortest_path_length(sub)
    diameter = nx.diameter(sub)
    radius = nx.radius(sub)
    efficiency = nx.global_efficiency(sub)
    return {
        "avgShortestPath": round(float(avg_shortest), 4),
        "diameter": int(diameter),
        "radius": int(radius),
        "globalEfficiency": round(float(efficiency), 4),
    }


def _betweenness_payload(before_graph: nx.Graph, after_graph: nx.Graph) -> list[dict[str, Any]]:
    before_scores = nx.betweenness_centrality(before_graph, normalized=True, weight="weight")
    after_scores = nx.betweenness_centrality(after_graph, normalized=True, weight="weight")
    before_ranked = sorted(before_scores.items(), key=lambda item: item[1], reverse=True)
    after_ranked = sorted(after_scores.items(), key=lambda item: item[1], reverse=True)
    before_rank = {str(node): idx + 1 for idx, (node, _) in enumerate(before_ranked)}
    after_rank = {str(node): idx + 1 for idx, (node, _) in enumerate(after_ranked)}
    top_ids = [str(node) for node, _ in after_ranked[:5]]
    top_ids = list(dict.fromkeys(top_ids))
    rows: list[dict[str, Any]] = []
    for node_id in top_ids:
        before_pos = before_rank.get(node_id, 999)
        after_pos = after_rank.get(node_id, 999)
        if before_pos > 5 and after_pos <= 5:
            trend = "新进入 Top5"
        elif after_pos < before_pos:
            trend = f"上升 {before_pos - after_pos} 位"
        elif after_pos > before_pos:
            trend = f"下降 {after_pos - before_pos} 位"
        else:
            trend = "排名不变"
        rows.append(
            {
                "nodeId": node_id,
                "label": _node_name(after_graph if node_id in after_graph.nodes else before_graph, node_id),
                "beforeRank": None if before_pos > 5 else before_pos,
                "afterRank": None if after_pos > 5 else after_pos,
                "beforeScore": round(float(before_scores.get(node_id, 0.0)), 4),
                "afterScore": round(float(after_scores.get(node_id, 0.0)), 4),
                "trend": trend,
            }
        )
    return rows


def _diff_payload(before_graph: nx.Graph, after_graph: nx.Graph) -> dict[str, list[dict[str, Any]]]:
    before_nodes = {str(node): _node_name(before_graph, str(node)) for node in before_graph.nodes()}
    after_nodes = {str(node): _node_name(after_graph, str(node)) for node in after_graph.nodes()}
    before_node_ids = set(before_nodes.keys())
    after_node_ids = set(after_nodes.keys())
    node_changes = []
    for node_id in sorted(after_node_ids - before_node_ids):
        node_changes.append({"type": "新增", "nodeId": node_id, "label": after_nodes[node_id]})
    for node_id in sorted(before_node_ids - after_node_ids):
        node_changes.append({"type": "删除", "nodeId": node_id, "label": before_nodes[node_id]})

    before_edges: dict[tuple[str, str], dict[str, Any]] = {}
    for source, target, attrs in before_graph.edges(data=True):
        key = _edge_key(before_graph, str(source), str(target))
        before_edges[key] = {"source": str(source), "target": str(target), "attrs": attrs}
    after_edges: dict[tuple[str, str], dict[str, Any]] = {}
    for source, target, attrs in after_graph.edges(data=True):
        key = _edge_key(after_graph, str(source), str(target))
        after_edges[key] = {"source": str(source), "target": str(target), "attrs": attrs}

    edge_changes = []
    for key in sorted(set(after_edges.keys()) - set(before_edges.keys())):
        edge = after_edges[key]
        edge_changes.append(
            {
                "type": "新增",
                "source": _node_name(after_graph, edge["source"]),
                "target": _node_name(after_graph, edge["target"]),
            }
        )
    for key in sorted(set(before_edges.keys()) - set(after_edges.keys())):
        edge = before_edges[key]
        edge_changes.append(
            {
                "type": "删除",
                "source": _node_name(before_graph, edge["source"]),
                "target": _node_name(before_graph, edge["target"]),
            }
        )

    weight_changes = []
    for key in sorted(set(before_edges.keys()) & set(after_edges.keys())):
        before_edge = before_edges[key]
        after_edge = after_edges[key]
        before_metric = _edge_metric_snapshot(before_edge["attrs"])
        after_metric = _edge_metric_snapshot(after_edge["attrs"])
        changed_fields = {}
        for field in ["weight", "distance", "time", "cost", "toll"]:
            before_val = before_metric.get(field)
            after_val = after_metric.get(field)
            if before_val != after_val:
                changed_fields[field] = {"before": before_val, "after": after_val}
        if changed_fields:
            weight_changes.append(
                {
                    "source": _node_name(after_graph, after_edge["source"]),
                    "target": _node_name(after_graph, after_edge["target"]),
                    "fields": changed_fields,
                }
            )
    return {
        "nodeChanges": node_changes,
        "edgeChanges": edge_changes,
        "weightChanges": weight_changes,
    }


def _pair_metric(label: str, old_value: Any, new_value: Any, better: str, epsilon: float = 1e-9) -> dict[str, Any]:
    trend, color = _metric_delta(old_value, new_value, better, epsilon)
    return {"label": label, "old": old_value, "new": new_value, "trend": trend, "color": color}


def compare_graphs(before_graph: nx.Graph, after_graph: nx.Graph) -> dict[str, Any]:
    before_structure = _structure_metrics(before_graph)
    after_structure = _structure_metrics(after_graph)
    before_connectivity = _connectivity_metrics(before_graph)
    after_connectivity = _connectivity_metrics(after_graph)
    before_path = _path_metrics(before_graph)
    after_path = _path_metrics(after_graph)
    structure_metrics = [
        _pair_metric("节点数", before_structure["nodeCount"], after_structure["nodeCount"], "higher"),
        _pair_metric("边数", before_structure["edgeCount"], after_structure["edgeCount"], "higher"),
        _pair_metric("图密度", before_structure["density"], after_structure["density"], "higher", 1e-4),
        _pair_metric("平均度数", before_structure["avgDegree"], after_structure["avgDegree"], "higher", 0.05),
        {"label": "最大度数节点", "old": before_structure["maxDegreeNode"], "new": after_structure["maxDegreeNode"], "trend": "neutral", "color": "blue"},
        _pair_metric("孤立节点数", before_structure["isolatedCount"], after_structure["isolatedCount"], "lower"),
    ]
    connectivity_metrics = [
        _pair_metric("全连通状态", int(before_connectivity["fullyConnected"]), int(after_connectivity["fullyConnected"]), "higher"),
        _pair_metric("强连通分量数", before_connectivity["sccCount"], after_connectivity["sccCount"], "lower"),
        _pair_metric("桥数量", before_connectivity["bridgeCount"], after_connectivity["bridgeCount"], "lower"),
        _pair_metric("割点数量", before_connectivity["articulationCount"], after_connectivity["articulationCount"], "lower"),
    ]
    path_metrics = [
        _pair_metric("平均最短路径长度", before_path["avgShortestPath"], after_path["avgShortestPath"], "lower", 1e-4),
        _pair_metric("图直径", before_path["diameter"], after_path["diameter"], "lower"),
        _pair_metric("图半径", before_path["radius"], after_path["radius"], "lower"),
        _pair_metric("全局效率", before_path["globalEfficiency"], after_path["globalEfficiency"], "higher", 1e-4),
    ]
    efficiency_trend, _ = _metric_delta(
        before_path["globalEfficiency"],
        after_path["globalEfficiency"],
        "higher",
        1e-4,
    )
    path_verdict = "整体通达性基本不变"
    if efficiency_trend == "better":
        path_verdict = "整体通达性变好"
    if efficiency_trend == "worse":
        path_verdict = "整体通达性变差"
    return {
        "summary": {
            "before": {
                "nodeCount": before_structure["nodeCount"],
                "edgeCount": before_structure["edgeCount"],
            },
            "after": {
                "nodeCount": after_structure["nodeCount"],
                "edgeCount": after_structure["edgeCount"],
            },
            "pathVerdict": path_verdict,
        },
        "structureMetrics": structure_metrics,
        "connectivityMetrics": connectivity_metrics,
        "pathMetrics": path_metrics,
        "centralityTop5": _betweenness_payload(before_graph, after_graph),
        "diff": _diff_payload(before_graph, after_graph),
    }
