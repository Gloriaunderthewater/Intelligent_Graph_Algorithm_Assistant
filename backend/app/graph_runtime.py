import ast
import json
import math
import os
import random
import re
import urllib.error
import urllib.request
from typing import Optional, Tuple, Union

import networkx as nx

from .domain_router import resolve_domain_intent, resolve_query_mode, should_route_rule_first
from .executors.general_executor import execute_general_intent
from .executors.traffic_executor import execute_traffic_intent  
from .schemas import GraphData

ALL_PAIRS_CACHE: dict[tuple, dict] = {}


def graph_data_to_nx(graph_data: Optional[GraphData]) -> nx.Graph:
    graph = nx.DiGraph() if graph_data and graph_data.directed else nx.Graph()
    if graph_data is None:
        return graph
    for node in graph_data.nodes:
        graph.add_node(
            str(node.id),
            label=node.label,
            size=node.size,
            style=node.style or {},
            x=node.x,
            y=node.y,
        )
    for edge in graph_data.edges:
        attrs = {}
        if edge.weight is not None:
            attrs["weight"] = edge.weight
        if edge.style is not None:
            attrs["style"] = edge.style
        graph.add_edge(str(edge.source), str(edge.target), **attrs)
    return graph


def nx_to_graph_data(graph: nx.Graph) -> GraphData:
    nodes = []
    for node_id, attrs in graph.nodes(data=True):
        nodes.append(
            {
                "id": str(node_id),
                "label": attrs.get("label") or str(node_id),
                "size": attrs.get("size"),
                "style": attrs.get("style") or {},
                "x": attrs.get("x"),
                "y": attrs.get("y"),
            }
        )
    edges = []
    for source, target, attrs in graph.edges(data=True):
        edge = {
            "source": str(source),
            "target": str(target),
        }
        if "weight" in attrs:
            edge["weight"] = attrs["weight"]
        if "style" in attrs:
            edge["style"] = attrs["style"]
        edges.append(edge)
    return GraphData(nodes=nodes, edges=edges, directed=bool(graph.is_directed()))


def normalize_sizes(graph: nx.Graph) -> None:
    if graph.number_of_nodes() == 0:
        return
    centrality = nx.degree_centrality(graph)
    values = list(centrality.values())
    low = min(values)
    high = max(values)
    for node, value in centrality.items():
        if high == low:
            size = 24
        else:
            size = 16 + (value - low) * 28 / (high - low)
        style = graph.nodes[node].get("style", {})
        graph.nodes[node]["style"] = style
        graph.nodes[node]["size"] = round(size, 2)


def ensure_node_positions(graph: nx.Graph, force_all: bool = False) -> None:
    if graph.number_of_nodes() == 0:
        return
    target_nodes = []
    for node_id, attrs in graph.nodes(data=True):
        if force_all or attrs.get("x") is None or attrs.get("y") is None:
            target_nodes.append(node_id)
    if not target_nodes:
        return
    node_count = graph.number_of_nodes()
    edge_count = graph.number_of_edges()
    density = nx.density(graph) if node_count > 1 else 0.0
    if node_count <= 12:
        base_scale = 520
        iterations = 280
    elif node_count <= 30:
        base_scale = 700
        iterations = 240
    elif node_count <= 80:
        base_scale = 920
        iterations = 200
    else:
        base_scale = 1180
        iterations = 160
    sparse_factor = max(0.9, min(1.9, 1.3 - density))
    scale = base_scale * sparse_factor
    k_factor = max(0.7, min(1.5, 1.25 - density))
    k = (2.8 / max(1, node_count ** 0.5)) * k_factor
    if edge_count <= node_count:
        k *= 1.12
    layout = nx.spring_layout(
        graph,
        seed=42,
        scale=scale,
        k=k,
        iterations=iterations,
    )
    layout = spread_close_nodes(layout, min_distance=max(58.0, min(140.0, scale / max(4.0, node_count ** 0.5))))
    for node_id in target_nodes:
        point = layout.get(node_id)
        if point is None:
            continue
        graph.nodes[node_id]["x"] = float(point[0])
        graph.nodes[node_id]["y"] = float(point[1])


def spread_close_nodes(
    layout: dict[object, Union[tuple[float, float], list[float]]],
    min_distance: float,
    iterations: int = 8,
) -> dict[object, tuple[float, float]]:
    points = {node: [float(pos[0]), float(pos[1])] for node, pos in layout.items()}
    if len(points) < 2:
        return {node: (pos[0], pos[1]) for node, pos in points.items()}
    min_sq = min_distance * min_distance
    for _ in range(iterations):
        moved = False
        nodes = list(points.keys())
        for idx in range(len(nodes)):
            first = nodes[idx]
            for jdx in range(idx + 1, len(nodes)):
                second = nodes[jdx]
                dx = points[first][0] - points[second][0]
                dy = points[first][1] - points[second][1]
                dist_sq = dx * dx + dy * dy
                if dist_sq >= min_sq:
                    continue
                moved = True
                if dist_sq < 1e-9:
                    angle = random.uniform(0.0, math.pi * 2)
                    dx = math.cos(angle)
                    dy = math.sin(angle)
                    dist = 1.0
                else:
                    dist = math.sqrt(dist_sq)
                push = (min_distance - dist) * 0.5
                ux = dx / dist
                uy = dy / dist
                points[first][0] += ux * push
                points[first][1] += uy * push
                points[second][0] -= ux * push
                points[second][1] -= uy * push
        if not moved:
            break
    return {node: (pos[0], pos[1]) for node, pos in points.items()}


def get_llm_api_key() -> str:
    return (os.getenv("GRAPH_LLM_API_KEY") or "").strip()


def get_llm_model() -> str:
    value = (os.getenv("GRAPH_LLM_MODEL") or "").strip()
    return value or "deepseek-chat"


def llm_enabled() -> bool:
    return bool(get_llm_api_key())


def llm_runtime_status() -> dict[str, object]:
    api_key = get_llm_api_key()
    model = get_llm_model()
    return {
        "enabled": bool(api_key),
        "has_api_key": bool(api_key),
        "model": model,
        "has_explicit_model_env": bool((os.getenv("GRAPH_LLM_MODEL") or "").strip()),
    }


import time

def execute_command(
    command: str, graph: nx.Graph
) -> Tuple[nx.Graph, str, str, str, Optional[str], Optional[float], Optional[str]]:
    start_time = time.time()
    query_mode = resolve_query_mode(command)
    if query_mode == "explain" and not llm_enabled():
        normalize_sizes(graph)
        ensure_node_positions(graph)
        duration = round(time.time() - start_time, 2)
        return (
            graph,
            "当前请求属于解释型问题，建议启用 LLM 后重试，或改为执行型指令（例如：找出该图关键节点）。",
            "result = 'explain mode requires llm'",
            "rule",
            "LLM disabled: missing GRAPH_LLM_API_KEY",
            duration,
            None,
        )
    if llm_enabled() and query_mode == "explain":
        try:
            llm_analysis = call_llm_explanation(command, graph)
            duration = round(time.time() - start_time, 2)
            return (
                graph,
                llm_analysis,
                "result = 'llm explanation'",
                "llm",
                None,
                duration,
                get_llm_model(),
            )
        except Exception as exc:
            rule_graph, rule_analysis, rule_code = execute_rule_command(command, graph)
            duration = round(time.time() - start_time, 2)
            return (
                rule_graph,
                rule_analysis,
                rule_code,
                "rule",
                str(exc),
                duration,
                None,
            )
    if llm_enabled() and query_mode == "mixed":
        llm_result, llm_error = execute_with_llm(command, graph)
        if llm_result is not None:
            llm_graph, llm_analysis, llm_code = llm_result
            duration = round(time.time() - start_time, 2)
            return (
                llm_graph,
                llm_analysis,
                llm_code,
                "llm",
                None,
                duration,
                get_llm_model(),
            )
        rule_graph, rule_analysis, rule_code = execute_rule_command(command, graph)
        duration = round(time.time() - start_time, 2)
        return (
            rule_graph,
            rule_analysis,
            rule_code,
            "rule",
            llm_error,
            duration,
            None,
        )
    if should_use_rule_first(command):
        rule_graph, rule_analysis, rule_code = execute_rule_command(command, graph)
        duration = round(time.time() - start_time, 2)
        return (
            rule_graph,
            rule_analysis,
            rule_code,
            "rule",
            None,
            duration,
            None,
        )
    if llm_enabled():
        llm_result, llm_error = execute_with_llm(command, graph)
        if llm_result is not None:
            llm_graph, llm_analysis, llm_code = llm_result
            duration = round(time.time() - start_time, 2)
            return (
                llm_graph,
                llm_analysis,
                llm_code,
                "llm",
                None,
                duration,
                get_llm_model(),
            )
        if likely_explanation_request(command):
            try:
                llm_analysis = call_llm_explanation(command, graph)
                duration = round(time.time() - start_time, 2)
                return (
                    graph,
                    llm_analysis,
                    "result = 'llm explanation'",
                    "llm",
                    llm_error,
                    duration,
                    get_llm_model(),
                )
            except Exception:
                pass
        rule_graph, rule_analysis, rule_code = execute_rule_command(command, graph)
        duration = round(time.time() - start_time, 2)
        return (
            rule_graph,
            rule_analysis,
            rule_code,
            "rule",
            llm_error,
            duration,
            None,
        )
    rule_graph, rule_analysis, rule_code = execute_rule_command(command, graph)
    duration = round(time.time() - start_time, 2)
    return (
        rule_graph,
        rule_analysis,
        rule_code,
        "rule",
        "LLM disabled: missing GRAPH_LLM_API_KEY",
        duration,
        None,
    )


def likely_explanation_request(command: str) -> bool:
    clean = (command or "").strip()
    if not clean:
        return False
    markers = [
        "讲解",
        "讲一下",
        "解释",
        "说明",
        "介绍",
        "为什么",
        "原理",
        "哪种方法",
        "比较合适",
        "怎么选",
    ]
    return any(marker in clean for marker in markers)


def call_llm_explanation(command: str, graph: nx.Graph) -> str:
    api_base = os.getenv("GRAPH_LLM_API_BASE", "https://api.deepseek.com")
    api_key = get_llm_api_key()
    model = get_llm_model()
    url = api_base.rstrip("/") + "/chat/completions"
    node_count = graph.number_of_nodes()
    edge_count = graph.number_of_edges()
    directed = "有向图" if graph.is_directed() else "无向图"
    nodes_preview = [node_display_name(graph, node) for node in list(graph.nodes())[:8]]
    system_prompt = (
        "你是图算法讲解助手。请基于给定图信息进行中文解释。"
        "不要输出代码，不要要求用户补充技术细节。"
        "若信息不足，请先基于当前图给出可执行建议。"
    )
    user_prompt = (
        f"用户问题：{command}\n"
        f"当前图类型：{directed}\n"
        f"当前图节点数：{node_count}\n"
        f"当前图边数：{edge_count}\n"
        f"节点样例：{', '.join(nodes_preview) if nodes_preview else '无'}\n"
        "请直接输出中文分析结论。"
    )
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    request = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read().decode("utf-8")
    data = json.loads(body)
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("LLM 返回为空")
    message = choices[0].get("message") or {}
    content = str(message.get("content") or "").strip()
    if not content:
        raise ValueError("LLM 返回内容为空")
    return content


def should_use_rule_first(command: str) -> bool:
    clean = (command or "").strip()
    if not clean:
        return True
    return should_route_rule_first(clean)


def execute_rule_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    clean_command = command.strip()
    if not clean_command:
        return graph, "指令为空，请输入有效的图操作命令。", "result = 'empty command'"
    domain, intent = resolve_domain_intent(clean_command)
    if domain == "traffic":
        traffic_result = execute_traffic_intent(
            intent,
            clean_command,
            graph,
            handle_delete_node=execute_delete_nodes_command,
            handle_delete_edge=execute_delete_edges_command,
            handle_shortest_path=execute_route_query,
            handle_path_enumeration=execute_path_enumeration_query,
            handle_reachability=execute_reachability_query,
            handle_build_graph=execute_traffic_build_graph_command,
            handle_all_pairs=execute_all_pairs_shortest_paths_query,
            handle_bridge_detection=execute_bridge_detection_query,
            handle_bridge_impact=execute_bridge_impact_query,
            handle_articulation_points=execute_articulation_points_query,
            handle_connected_components=execute_connected_components_query,
        )
        if traffic_result is not None:
            return traffic_result
    if domain == "general":
        general_result = execute_general_intent(
            intent,
            clean_command,
            graph,
            handle_graph_analysis=execute_graph_analysis_command,
            handle_generate_ba=execute_generate_ba_command,
            handle_generate_ws=execute_generate_ws_command,
            handle_generate_bipartite=execute_generate_bipartite_command,
            handle_generate_grid=execute_generate_grid_command,
            handle_generate_complete=execute_generate_complete_command,
            handle_generate_cycle=execute_generate_cycle_command,
            handle_generate_star=execute_generate_star_command,
            handle_generate_tree=execute_generate_tree_command,
            handle_generate_random=execute_random_graph_command,
            handle_key_node=execute_key_node_command,
            handle_delete_shortest_path=execute_delete_shortest_path_command,
            handle_set_edge_weight=execute_set_edge_weight_command,
        )
        if general_result is not None:
            return general_result
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = (
        "未命中词典意图，已保留当前图不变。"
        "你可以尝试更明确的表达，例如："
        "从节点1到节点9最短路径、从节点1出发可达哪些点、"
        "从1->9一共有哪几种路径、删除节点3、删除边 3-9、"
        "生成10个节点随机图、生成20节点无标度图。"
    )
    code = "result = 'intent not matched by lexicon'"
    return graph, analysis, code


def execute_with_llm(command: str, graph: nx.Graph) -> Tuple[Optional[Tuple[nx.Graph, str, str]], Optional[str]]:
    prompt_error = ""
    for _ in range(2):
        try:
            response_text = call_llm(command, graph, prompt_error)
            extracted_code = extract_python_code(response_text)
            code = strip_import_statements(extracted_code)
            validate_generated_code(code)
            updated_graph, analysis = run_generated_code(graph, code)
            if detect_traffic_context(command) and any(
                token in command for token in ["距离", "时间", "费用", "最短", "最快", "最省", "路网", "交通"]
            ):
                ensure_traffic_weight_integrity(updated_graph)
            normalize_sizes(updated_graph)
            ensure_node_positions(updated_graph)
            return (updated_graph, analysis, code), None
        except Exception as exc:
            prompt_error = str(exc)
    return None, prompt_error or "LLM execution failed"


def call_llm(command: str, graph: nx.Graph, previous_error: str) -> str:
    api_base = os.getenv("GRAPH_LLM_API_BASE", "https://api.deepseek.com")
    api_key = get_llm_api_key()
    model = get_llm_model()
    url = api_base.rstrip("/") + "/chat/completions"
    node_count = graph.number_of_nodes()
    edge_count = graph.number_of_edges()
    system_prompt = (
        "你是图算法助手。你只能输出可执行 Python 代码，不要输出解释。"
        "可使用对象仅有 G(networkx.Graph) 与 nx(networkx)。"
        "禁止 import、禁止文件读写、禁止网络访问、禁止系统命令。"
        "必须设置变量 result 为字符串分析结论。"
    )
    user_prompt = (
        f"用户指令：{command}\n"
        f"当前图节点数：{node_count}\n"
        f"当前图边数：{edge_count}\n"
        "请直接输出 Python 代码。"
    )
    if previous_error:
        user_prompt += f"\n上一次执行失败信息：{previous_error}\n请修复后重新生成完整代码。"
    payload = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    request = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read().decode("utf-8")
    data = json.loads(body)
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("LLM 返回为空")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if not content:
        raise ValueError("LLM 返回内容为空")
    return str(content)


def extract_python_code(text: str) -> str:
    matched = re.search(r"```python\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if matched:
        code = matched.group(1).strip()
    else:
        matched_plain = re.search(r"```\s*([\s\S]*?)```", text)
        if matched_plain:
            code = matched_plain.group(1).strip()
        else:
            code = text.strip()
    if not code:
        raise ValueError("未提取到可执行代码")
    return code


def strip_import_statements(code: str) -> str:
    cleaned_lines = []
    for line in code.splitlines():
        if re.match(r"^\s*(import\s+.+|from\s+\S+\s+import\s+.+)\s*$", line):
            continue
        cleaned_lines.append(line)
    cleaned = "\n".join(cleaned_lines).strip()
    if not cleaned:
        raise ValueError("代码清洗后为空")
    return cleaned


def validate_generated_code(code: str) -> None:
    tree = ast.parse(code)
    banned_modules = {"os", "sys", "subprocess", "pathlib", "shutil", "socket", "requests", "httpx"}
    banned_calls = {"open", "exec", "eval", "compile", "__import__", "input"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise ValueError("代码中包含 import，不允许执行")
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in banned_calls:
                raise ValueError(f"检测到危险调用: {node.func.id}")
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                if node.func.value.id in banned_modules:
                    raise ValueError(f"检测到危险模块调用: {node.func.value.id}")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("检测到双下划线符号，不允许执行")


def run_generated_code(graph: nx.Graph, code: str) -> Tuple[nx.Graph, str]:
    safe_builtins = {
        "len": len,
        "min": min,
        "max": max,
        "sum": sum,
        "any": any,
        "all": all,
        "zip": zip,
        "sorted": sorted,
        "list": list,
        "dict": dict,
        "set": set,
        "tuple": tuple,
        "float": float,
        "int": int,
        "str": str,
        "abs": abs,
        "round": round,
        "range": range,
        "enumerate": enumerate,
        "print": print,
    }
    safe_globals = {
        "__builtins__": safe_builtins,
        "nx": nx,
        "G": graph.copy(),
        "random": random,
    }
    safe_locals = {}
    exec(compile(code, "<llm_generated>", "exec"), safe_globals, safe_locals)
    maybe_graph = safe_locals.get("G", safe_globals.get("G"))
    if not isinstance(maybe_graph, nx.Graph):
        raise ValueError("执行后未得到有效图对象 G")
    maybe_result = safe_locals.get("result", safe_globals.get("result", ""))
    analysis = str(maybe_result).strip()
    if not analysis:
        analysis = "图操作执行完成。"
    return maybe_graph, analysis


def extract_first_number(text: str, default: int) -> int:
    matched = re.search(r"\d+", text)
    if not matched:
        return default
    value = int(matched.group(0))
    if value < 2:
        return 2
    if value > 100:
        return 100
    return value


def extract_second_number(text: str, default: int) -> int:
    matched = re.findall(r"\d+", text)
    if len(matched) < 2:
        return default
    value = int(matched[1])
    if value < 1:
        return 1
    if value > 100:
        return 100
    return value


def extract_probability(text: str, default: float) -> float:
    percent_match = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    if percent_match:
        value = float(percent_match.group(1)) / 100.0
        return min(max(value, 0.01), 0.99)
    decimal_match = re.search(r"0?\.\d+", text)
    if decimal_match:
        value = float(decimal_match.group(0))
        return min(max(value, 0.01), 0.99)
    return default


def detect_directed(command: str) -> bool:
    return any(token in command for token in ["有向", "单向", "方向图", "DAG"])


def detect_weighted(command: str) -> bool:
    return any(token in command for token in ["加权", "权重"])


def detect_traffic_context(command: str) -> bool:
    return any(token in command for token in ["交通", "路网", "道路", "通勤", "路线", "城市道路"])


def assign_random_weights(graph: nx.Graph) -> None:
    for source, target in graph.edges():
        graph[source][target]["weight"] = round(random.uniform(0.5, 10.0), 2)


def assign_random_traffic_weights(graph: nx.Graph) -> None:
    for source, target in graph.edges():
        edge_attrs = graph[source][target]
        distance = round(random.uniform(2.0, 50.0), 2)
        speed = random.uniform(25.0, 95.0)
        time_cost = round(distance / speed * 60, 2)
        money_cost = round(distance * random.uniform(0.2, 0.9), 2)
        toll = random.random() < 0.25
        style = edge_attrs.get("style", {})
        style["distance"] = distance
        style["time"] = time_cost
        style["cost"] = money_cost
        style["toll"] = toll
        edge_attrs["style"] = style
        edge_attrs["distance"] = distance
        edge_attrs["time"] = time_cost
        edge_attrs["cost"] = money_cost
        edge_attrs["weight"] = distance


def ensure_traffic_weight_integrity(graph: nx.Graph) -> None:
    for source, target in graph.edges():
        edge_attrs = graph[source][target]
        style = edge_attrs.get("style", {})
        distance = edge_attrs.get("distance", style.get("distance"))
        time_cost = edge_attrs.get("time", style.get("time"))
        money_cost = edge_attrs.get("cost", style.get("cost"))
        if not _is_positive_number(distance):
            distance = round(random.uniform(2.0, 50.0), 2)
        if not _is_positive_number(time_cost):
            speed = random.uniform(25.0, 95.0)
            time_cost = round(float(distance) / speed * 60, 2)
        if not _is_positive_number(money_cost):
            money_cost = round(float(distance) * random.uniform(0.2, 0.9), 2)
        style["distance"] = float(distance)
        style["time"] = float(time_cost)
        style["cost"] = float(money_cost)
        if "toll" not in style:
            style["toll"] = random.random() < 0.25
        edge_attrs["style"] = style
        edge_attrs["distance"] = float(distance)
        edge_attrs["time"] = float(time_cost)
        edge_attrs["cost"] = float(money_cost)
        if not _is_positive_number(edge_attrs.get("weight")):
            edge_attrs["weight"] = float(distance)


def _is_positive_number(value: object) -> bool:
    try:
        return float(value) > 0
    except Exception:
        return False


def decorate_graph(base_graph: nx.Graph, command: str, directed: bool) -> nx.Graph:
    graph = nx.DiGraph() if directed else nx.Graph()
    weighted = detect_weighted(command)
    for idx, node in enumerate(base_graph.nodes()):
        node_name = str(node + 1) if isinstance(node, int) else str(node)
        graph.add_node(node_name, label=f"节点{node_name}", style={"fill": "#69c0ff"})
    for source, target in base_graph.edges():
        source_name = str(source + 1) if isinstance(source, int) else str(source)
        target_name = str(target + 1) if isinstance(target, int) else str(target)
        edge_style = {"endArrow": bool(directed)} if directed else {}
        attrs = {"style": edge_style} if edge_style else {}
        if weighted:
            attrs["weight"] = round(random.uniform(0.5, 10.0), 2)
        graph.add_edge(source_name, target_name, **attrs)
    normalize_sizes(graph)
    ensure_node_positions(graph, force_all=True)
    return graph


def execute_generate_ba_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 20)
    m = extract_second_number(command, 2)
    m = max(1, min(m, count - 1))
    base_graph = nx.barabasi_albert_graph(count, m, seed=random.randint(1, 9999))
    new_graph = decorate_graph(base_graph, command, directed=False)
    analysis = f"已生成 BA 无标度网络，节点 {count} 个，边 {new_graph.number_of_edges()} 条。"
    code = (
        f"G = nx.barabasi_albert_graph({count}, {m})\n"
        "result = 'ba graph generated'"
    )
    return new_graph, analysis, code


def execute_generate_ws_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 20)
    k = extract_second_number(command, 4)
    if k % 2 == 1:
        k += 1
    k = max(2, min(k, count - 1 if (count - 1) % 2 == 0 else count - 2))
    probability = extract_probability(command, 0.2)
    base_graph = nx.watts_strogatz_graph(count, k, probability, seed=random.randint(1, 9999))
    new_graph = decorate_graph(base_graph, command, directed=False)
    analysis = f"已生成 WS 小世界网络，节点 {count} 个，边 {new_graph.number_of_edges()} 条。"
    code = (
        f"G = nx.watts_strogatz_graph({count}, {k}, {probability})\n"
        "result = 'ws graph generated'"
    )
    return new_graph, analysis, code


def execute_generate_bipartite_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    left = extract_first_number(command, 6)
    right = extract_second_number(command, 6)
    base_graph = nx.complete_bipartite_graph(left, right)
    new_graph = decorate_graph(base_graph, command, directed=False)
    for node in range(left):
        node_id = str(node)
        style = new_graph.nodes[node_id].get("style", {})
        style["fill"] = "#91d5ff"
        new_graph.nodes[node_id]["style"] = style
    for node in range(left, left + right):
        node_id = str(node)
        style = new_graph.nodes[node_id].get("style", {})
        style["fill"] = "#ffd591"
        new_graph.nodes[node_id]["style"] = style
    analysis = f"已生成完全二分图 K({left},{right})，节点 {left + right} 个。"
    code = (
        f"G = nx.complete_bipartite_graph({left}, {right})\n"
        "result = 'bipartite graph generated'"
    )
    return new_graph, analysis, code


def execute_generate_grid_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    rows = extract_first_number(command, 4)
    cols = extract_second_number(command, 4)
    grid = nx.grid_2d_graph(rows, cols)
    mapping = {node: f"{node[0] + 1}-{node[1] + 1}" for node in grid.nodes()}
    base_graph = nx.relabel_nodes(grid, mapping)
    new_graph = decorate_graph(base_graph, command, directed=False)
    analysis = f"已生成 {rows}×{cols} 网格图，节点 {new_graph.number_of_nodes()} 个。"
    code = (
        f"G = nx.grid_2d_graph({rows}, {cols})\n"
        "result = 'grid graph generated'"
    )
    return new_graph, analysis, code


def execute_generate_complete_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 8)
    base_graph = nx.complete_graph(count)
    new_graph = decorate_graph(base_graph, command, directed=False)
    analysis = f"已生成完全图 K{count}，边数 {new_graph.number_of_edges()}。"
    code = (
        f"G = nx.complete_graph({count})\n"
        "result = 'complete graph generated'"
    )
    return new_graph, analysis, code


def execute_generate_cycle_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 10)
    base_graph = nx.cycle_graph(count)
    new_graph = decorate_graph(base_graph, command, directed=False)
    analysis = f"已生成环形图，节点 {count} 个。"
    code = (
        f"G = nx.cycle_graph({count})\n"
        "result = 'cycle graph generated'"
    )
    return new_graph, analysis, code


def execute_generate_star_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 10)
    base_graph = nx.star_graph(max(1, count - 1))
    new_graph = decorate_graph(base_graph, command, directed=False)
    analysis = f"已生成星型图，节点 {new_graph.number_of_nodes()} 个。"
    code = (
        f"G = nx.star_graph({max(1, count - 1)})\n"
        "result = 'star graph generated'"
    )
    return new_graph, analysis, code


def execute_generate_tree_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 12)
    base_graph = nx.random_tree(count, seed=random.randint(1, 9999))
    new_graph = decorate_graph(base_graph, command, directed=False)
    analysis = f"已生成随机树，节点 {count} 个，边 {new_graph.number_of_edges()} 条。"
    code = (
        f"G = nx.random_tree({count})\n"
        "result = 'tree graph generated'"
    )
    return new_graph, analysis, code


def execute_traffic_build_graph_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 10)
    probability = extract_probability(command, 0.28)
    directed = detect_directed(command) or ("单行" in command)
    random_graph = nx.gnp_random_graph(
        count,
        probability,
        seed=random.randint(1, 9999),
        directed=directed,
    )
    new_graph = decorate_graph(random_graph, command + " 加权", directed=directed)
    assign_random_traffic_weights(new_graph)
    analysis = (
        f"交通路网图已生成，节点数：{count}，边数：{new_graph.number_of_edges()}，"
        "每条边包含距离(km)、时间(min)、费用(元)属性。"
    )
    code = (
        f"G = nx.gnp_random_graph({count}, {probability}, directed={directed})\n"
        "result = 'traffic graph generated'"
    )
    return new_graph, analysis, code


def execute_graph_analysis_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    node_count = graph.number_of_nodes()
    edge_count = graph.number_of_edges()
    density = nx.density(graph)
    avg_degree = (sum(dict(graph.degree()).values()) / node_count) if node_count > 0 else 0
    if graph.is_directed():
        connected_text = "弱连通" if nx.is_weakly_connected(graph) else "非弱连通"
        graph_type = "有向图"
    else:
        connected_text = "连通" if nx.is_connected(graph) else "非连通"
        graph_type = "无向图"
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = (
        f"图分析结果：该图为{graph_type}，节点数 {node_count}，边数 {edge_count}，"
        f"连通性 {connected_text}，密度 {density:.3f}，平均度 {avg_degree:.2f}。"
    )
    code = (
        "node_count = G.number_of_nodes()\n"
        "edge_count = G.number_of_edges()\n"
        "result = 'graph analyzed'"
    )
    return graph, analysis, code


def execute_random_graph_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    count = extract_first_number(command, 10)
    probability = extract_probability(command, 0.25)
    directed = detect_directed(command)
    traffic_mode = detect_traffic_context(command)
    weighted = detect_weighted(command) or traffic_mode
    random_graph = nx.gnp_random_graph(
        count,
        probability,
        seed=random.randint(1, 9999),
        directed=directed,
    )
    new_graph = decorate_graph(random_graph, command, directed=directed)
    if traffic_mode:
        assign_random_traffic_weights(new_graph)
    elif weighted:
        assign_random_weights(new_graph)
    analysis = (
        f"已生成包含 {count} 个节点的{'有向' if directed else '无向'}随机网络，"
        f"当前边数为 {new_graph.number_of_edges()}。"
    )
    code = (
        f"G = nx.gnp_random_graph({count}, {probability}, directed={directed})\n"
        "result = 'random graph generated'"
    )
    return new_graph, analysis, code


def execute_key_node_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    algorithm_key = detect_key_node_algorithm(command)
    centrality, algorithm_name = compute_key_node_scores(graph, algorithm_key)
    key_node = max(centrality, key=centrality.get)
    for node in graph.nodes():
        style = graph.nodes[node].get("style", {})
        style["fill"] = "#ff4d4f" if node == key_node else "#69c0ff"
        graph.nodes[node]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = f"节点 {key_node} 的{algorithm_name}最高，已将其标红。"
    code = build_key_node_code_snippet(algorithm_key)
    return graph, analysis, code


def detect_key_node_algorithm(command: str) -> str:
    clean = (command or "").lower()
    if any(token in clean for token in ["度中心性", "degree"]):
        return "degree"
    if any(token in clean for token in ["接近中心性", "closeness"]):
        return "closeness"
    if any(token in clean for token in ["特征向量", "eigenvector", "eigen"]):
        return "eigenvector"
    if any(token in clean for token in ["pagerank", "page rank"]):
        return "pagerank"
    return "betweenness"


def compute_key_node_scores(graph: nx.Graph, algorithm_key: str) -> Tuple[dict, str]:
    if algorithm_key == "degree":
        return nx.degree_centrality(graph), "度中心性"
    if algorithm_key == "closeness":
        return nx.closeness_centrality(graph, distance="weight"), "接近中心性"
    if algorithm_key == "eigenvector":
        try:
            return nx.eigenvector_centrality_numpy(graph, weight="weight"), "特征向量中心性"
        except Exception:
            return nx.pagerank(graph, weight="weight"), "PageRank（特征向量未收敛，已回退）"
    if algorithm_key == "pagerank":
        return nx.pagerank(graph, weight="weight"), "PageRank"
    return nx.betweenness_centrality(graph, weight="weight"), "中介中心性"


def build_key_node_code_snippet(algorithm_key: str) -> str:
    if algorithm_key == "degree":
        return (
            "scores = nx.degree_centrality(G)\n"
            "key = max(scores, key=scores.get)\n"
            "result = f'key node: {key}'"
        )
    if algorithm_key == "closeness":
        return (
            "scores = nx.closeness_centrality(G, distance='weight')\n"
            "key = max(scores, key=scores.get)\n"
            "result = f'key node: {key}'"
        )
    if algorithm_key == "eigenvector":
        return (
            "scores = nx.eigenvector_centrality_numpy(G, weight='weight')\n"
            "key = max(scores, key=scores.get)\n"
            "result = f'key node: {key}'"
        )
    if algorithm_key == "pagerank":
        return (
            "scores = nx.pagerank(G, weight='weight')\n"
            "key = max(scores, key=scores.get)\n"
            "result = f'key node: {key}'"
        )
    return (
        "scores = nx.betweenness_centrality(G, weight='weight')\n"
        "key = max(scores, key=scores.get)\n"
        "result = f'key node: {key}'"
    )


def execute_delete_shortest_path_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() <= 1:
        return graph, "节点数量不足，无法执行删除最短路径节点操作。", "result = 'not enough nodes'"
    analysis_graph = graph.to_undirected() if graph.is_directed() else graph
    component_nodes = max(nx.connected_components(analysis_graph), key=len)
    subgraph = analysis_graph.subgraph(component_nodes).copy()
    farthest_pair = None
    farthest_distance = -1
    for source in subgraph.nodes():
        lengths = nx.single_source_shortest_path_length(subgraph, source)
        for target, dist in lengths.items():
            if dist > farthest_distance:
                farthest_distance = dist
                farthest_pair = (source, target)
    if farthest_pair is None:
        return graph, "未找到可删除的最短路径。", "result = 'no path found'"
    path_nodes = nx.shortest_path(subgraph, farthest_pair[0], farthest_pair[1])
    graph.remove_nodes_from(path_nodes)
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = f"已删除路径上的节点：{', '.join(path_nodes)}。删除后剩余节点 {graph.number_of_nodes()} 个。"
    code = (
        "path = nx.shortest_path(G, source, target)\n"
        "G.remove_nodes_from(path)\n"
        "result = 'path nodes removed'"
    )
    return graph, analysis, code


def choose_shortest_path_algorithm(
    graph: nx.Graph,
    metric: str,
    *,
    for_all_pairs: bool = False,
) -> Tuple[str, str]:
    node_count = graph.number_of_nodes()
    edge_count = graph.number_of_edges()
    has_negative = graph_has_negative_metric(graph, metric)
    if for_all_pairs:
        if has_negative:
            return "Floyd-Warshall", "请求为全对最短路且存在负权边，选用 Floyd-Warshall 统一计算全部节点对。"
        if node_count <= 150:
            return "Floyd-Warshall", "请求为全对最短路且图规模适中，选用 Floyd-Warshall 一次计算可复用。"
        return "Johnson", "请求为全对最短路且图规模较大，选用 Johnson 以提升稀疏图性能。"
    if has_negative:
        return "Bellman-Ford", "检测到负权边，Dijkstra 不适用，选用 Bellman-Ford。"
    if node_count >= 2000 or edge_count >= 10000:
        return "Bidirectional-Dijkstra", "图规模较大且无负权，选用双向 Dijkstra 提升单源到单目标查询效率。"
    return "Dijkstra", "图为非负权单对最短路查询，选用 Dijkstra。"


def graph_metric_signature(graph: nx.Graph, metric: str) -> tuple:
    nodes = tuple(sorted(str(node) for node in graph.nodes()))
    edges = []
    for source, target, attrs in graph.edges(data=True):
        left = str(source)
        right = str(target)
        if not graph.is_directed() and left > right:
            left, right = right, left
        edges.append((left, right, round(get_metric_value(attrs, metric), 6)))
    edges.sort()
    return graph.is_directed(), metric, nodes, tuple(edges)


def node_display_name(graph: nx.Graph, node_id: Union[str, int]) -> str:
    attrs = graph.nodes.get(node_id, {})
    label = str(attrs.get("label") or "").strip()
    return label or str(node_id)


def execute_route_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    source_token, target_token = extract_route_endpoints(command)
    if not source_token or not target_token:
        return graph, "请使用“从A到B”的格式指定起点和终点。", "result = 'missing endpoints'"
    source = resolve_node_identifier(graph, source_token)
    target = resolve_node_identifier(graph, target_token)
    if source is None or target is None:
        missing = []
        if source is None:
            missing.append(source_token)
        if target is None:
            missing.append(target_token)
        return graph, f"图中不存在 {', '.join(missing)}", "result = 'node not found'"
    metric = extract_metric_key(command)
    if metric in {"time", "cost", "toll"} and not graph_has_metric_values(graph, metric):
        available_metrics = detect_available_metrics(graph)
        available_text = "、".join(available_metrics) if available_metrics else "无"
        return (
            graph,
            f"当前图未提供 {metric} 指标，无法按该指标计算最短路。当前可用指标：{available_text}。"
            "你可以改用“最短路径/按weight最短”，或在新增连线时选择对应权重模式。",
            "result = 'metric not available'",
        )
    weight_fn = lambda u, v, data: get_metric_value(data, metric)
    algorithm, reason = choose_shortest_path_algorithm(graph, metric, for_all_pairs=False)
    try:
        if algorithm == "Bellman-Ford":
            path = nx.bellman_ford_path(graph, source, target, weight=weight_fn)
        elif algorithm == "Bidirectional-Dijkstra":
            _, path = nx.bidirectional_dijkstra(graph, source, target, weight=weight_fn)
        else:
            path = nx.dijkstra_path(graph, source, target, weight=weight_fn)
    except nx.NetworkXNoPath:
        return graph, "起点与终点之间不存在可达路径。", "result = 'no path'"
    except nx.NetworkXUnbounded:
        return graph, "检测到负权环，无法给出有限最短路径。", "result = 'negative cycle'"
    total_cost = 0.0
    segments = []
    segments_display = []
    path_edges = set()
    for idx in range(len(path) - 1):
        left = path[idx]
        right = path[idx + 1]
        attrs = graph[left][right] if graph.has_edge(left, right) else graph[right][left]
        value = get_metric_value(attrs, metric)
        total_cost += value
        segments.append(f"{left}->{right}:{value:.2f}")
        left_display = node_display_name(graph, left)
        right_display = node_display_name(graph, right)
        segments_display.append(f"{left_display}->{right_display}:{value:.2f}")
        path_edges.add((left, right))
        if not graph.is_directed():
            path_edges.add((right, left))
    for source_node, target_node in graph.edges():
        style = graph[source_node][target_node].get("style", {})
        if (source_node, target_node) in path_edges:
            style["stroke"] = "#ff4d4f"
            style["lineWidth"] = 3
        else:
            style["stroke"] = "#91caff"
            style["lineWidth"] = 1
        graph[source_node][target_node]["style"] = style
    for node_id in graph.nodes():
        style = graph.nodes[node_id].get("style", {})
        style["fill"] = "#ff4d4f" if node_id in path else "#69c0ff"
        graph.nodes[node_id]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    path_display = [node_display_name(graph, node_id) for node_id in path]
    analysis = (
        f"推荐路线：{' -> '.join(path_display)}。总{metric}={total_cost:.2f}。分段：{'；'.join(segments_display)}。"
        f"算法：{algorithm}。选择原因：{reason}"
    )
    code = (
        f"algorithm = '{algorithm}'\n"
        "path = shortest_path(G, source, target)\n"
        "result = 'route computed'"
    )
    return graph, analysis, code


def execute_all_pairs_shortest_paths_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    metric = extract_metric_key(command)
    if metric in {"time", "cost", "toll"} and not graph_has_metric_values(graph, metric):
        available_metrics = detect_available_metrics(graph)
        available_text = "、".join(available_metrics) if available_metrics else "无"
        return (
            graph,
            f"当前图未提供 {metric} 指标，无法执行全对最短路。当前可用指标：{available_text}。"
            "你可以改用“最短路径/按weight最短”，或补充对应权重字段后再计算。",
            "result = 'metric not available all pairs'",
        )
    algorithm, reason = choose_shortest_path_algorithm(graph, metric, for_all_pairs=True)
    signature = graph_metric_signature(graph, metric)
    cache_key = (algorithm, signature)
    cache_hit = cache_key in ALL_PAIRS_CACHE
    if cache_hit:
        distance_map = ALL_PAIRS_CACHE[cache_key]
    else:
        calc_graph = graph.copy()
        for source, target, attrs in calc_graph.edges(data=True):
            attrs["__metric__"] = get_metric_value(attrs, metric)
        if algorithm == "Johnson":
            path_map = nx.johnson(calc_graph, weight="__metric__")
            distance_map = {}
            for source, target_paths in path_map.items():
                distance_map[source] = {}
                for target, path in target_paths.items():
                    if len(path) <= 1:
                        distance_map[source][target] = 0.0
                        continue
                    total = 0.0
                    for idx in range(len(path) - 1):
                        left = path[idx]
                        right = path[idx + 1]
                        total += get_metric_value(calc_graph[left][right], metric)
                    distance_map[source][target] = total
        else:
            distance_map = dict(nx.floyd_warshall(calc_graph, weight="__metric__"))
            if any(distance_map[node][node] < 0 for node in graph.nodes()):
                return graph, "检测到负权环，无法给出稳定的全对最短路结果。", "result = 'negative cycle all pairs'"
        ALL_PAIRS_CACHE[cache_key] = distance_map
    pairs_preview = []
    finite_pairs = 0
    nodes_sorted = sorted(str(node) for node in graph.nodes())
    for left in nodes_sorted:
        row = distance_map.get(left, {})
        for right in nodes_sorted:
            if left == right:
                continue
            value = row.get(right)
            if value is None or value == float("inf"):
                continue
            finite_pairs += 1
            if len(pairs_preview) < 8:
                pairs_preview.append(f"{left}->{right}:{float(value):.2f}")
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = (
        f"已完成全对最短路计算，算法：{algorithm}。可达节点对 {finite_pairs} 组。"
        f"{'命中缓存并复用结果。' if cache_hit else '首次计算并已缓存结果。'}"
        f"示例：{'；'.join(pairs_preview) if pairs_preview else '暂无可达节点对。'}"
        f"选择原因：{reason}"
    )
    code = (
        f"algorithm = '{algorithm}'\n"
        "all_pairs = compute_all_pairs_shortest_path(G)\n"
        "result = 'all pairs shortest paths computed'"
    )
    return graph, analysis, code


def execute_articulation_points_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    analysis_graph = graph.to_undirected() if graph.is_directed() else graph.copy()
    articulation_points = sorted(str(node) for node in nx.articulation_points(analysis_graph))
    for node_id in graph.nodes():
        style = graph.nodes[node_id].get("style", {})
        style["fill"] = "#ff4d4f" if str(node_id) in articulation_points else "#69c0ff"
        graph.nodes[node_id]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    if not articulation_points:
        return graph, "未检测到割点，算法：Tarjan 割点检测。选择原因：需识别移除后导致连通性下降的关键路口。", "result = 'no articulation points'"
    analysis = (
        f"检测到关键路口（割点）：{', '.join(articulation_points)}。"
        "算法：Tarjan 割点检测。选择原因：可在线性复杂度识别移除后导致路网分裂的关键路口。"
    )
    code = "points = list(nx.articulation_points(G.to_undirected()))\nresult = 'articulation points computed'"
    return graph, analysis, code


def execute_bridge_detection_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_edges() == 0:
        return graph, "当前图中没有边，无法检测关键道路。", "result = 'no edges'"
    analysis_graph = graph.to_undirected() if graph.is_directed() else graph.copy()
    bridges = list(nx.bridges(analysis_graph))
    bridge_set = {tuple(sorted((str(left), str(right)))) for left, right in bridges}
    for source, target in graph.edges():
        style = graph[source][target].get("style", {})
        key = tuple(sorted((str(source), str(target))))
        if key in bridge_set:
            style["stroke"] = "#ff4d4f"
            style["lineWidth"] = 3
        else:
            style["stroke"] = "#91caff"
            style["lineWidth"] = 1
        graph[source][target]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    if not bridges:
        return graph, "未检测到桥（关键道路）。算法：Tarjan 桥检测。选择原因：用于识别断开后会增加连通分量的关键边。", "result = 'no bridges'"
    bridge_text = [f"{left}-{right}" for left, right in bridges[:12]]
    analysis = (
        f"检测到关键道路（桥）共 {len(bridges)} 条：{', '.join(bridge_text)}。这些道路断开后会造成路网分裂。"
        "算法：Tarjan 桥检测。选择原因：以线性复杂度找出所有关键道路。"
    )
    code = "bridges = list(nx.bridges(G.to_undirected()))\nresult = 'bridges computed'"
    return graph, analysis, code


def execute_bridge_impact_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_edges() == 0:
        return graph, "当前图中没有边，无法评估桥影响。", "result = 'no edges'"
    analysis_graph = graph.to_undirected() if graph.is_directed() else graph.copy()
    bridges = list(nx.bridges(analysis_graph))
    if not bridges:
        return graph, "未检测到桥，断开任一单边不会导致路网分裂。", "result = 'no bridges'"
    impact_rows = []
    total_nodes = analysis_graph.number_of_nodes()
    for left, right in bridges:
        temp_graph = analysis_graph.copy()
        temp_graph.remove_edge(left, right)
        components = sorted((len(component) for component in nx.connected_components(temp_graph)), reverse=True)
        largest = components[0] if components else 0
        affected = total_nodes - largest
        disconnected_pairs = 0
        if len(components) >= 2:
            disconnected_pairs = components[0] * components[1]
        impact_rows.append((str(left), str(right), affected, disconnected_pairs))
    impact_rows.sort(key=lambda row: (row[3], row[2]), reverse=True)
    top_left, top_right, top_affected, _ = impact_rows[0]
    bridge_set = {tuple(sorted((left, right))) for left, right, _, _ in impact_rows}
    worst_key = tuple(sorted((top_left, top_right)))
    for source, target in graph.edges():
        style = graph[source][target].get("style", {})
        key = tuple(sorted((str(source), str(target))))
        if key == worst_key:
            style["stroke"] = "#ff4d4f"
            style["lineWidth"] = 4
        elif key in bridge_set:
            style["stroke"] = "#fa8c16"
            style["lineWidth"] = 3
        else:
            style["stroke"] = "#91caff"
            style["lineWidth"] = 1
        graph[source][target]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    preview = [f"{left}-{right}:影响{affected}个节点" for left, right, affected, _ in impact_rows[:8]]
    analysis = (
        f"桥影响评估完成。影响最大的是 {top_left}-{top_right}，断开后将有 {top_affected} 个城市节点无法与主网络保持连通。"
        f"排序预览：{'；'.join(preview)}。"
        "算法：桥检测 + 连通分量评估。选择原因：先定位关键边，再量化断开后的连通性损失。"
    )
    code = "impact = evaluate_bridge_impact(G)\nresult = 'bridge impact evaluated'"
    return graph, analysis, code


def execute_connected_components_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    if graph.is_directed():
        components = [sorted(component, key=lambda x: str(x)) for component in nx.weakly_connected_components(graph)]
        connected = nx.is_weakly_connected(graph) if graph.number_of_nodes() > 0 else True
        component_name = "弱连通分量"
    else:
        components = [sorted(component, key=lambda x: str(x)) for component in nx.connected_components(graph)]
        connected = nx.is_connected(graph) if graph.number_of_nodes() > 0 else True
        component_name = "连通分量"
    components.sort(key=lambda part: len(part), reverse=True)
    for idx, component in enumerate(components):
        color = "#ff4d4f" if idx == 0 else "#69c0ff"
        for node_id in component:
            style = graph.nodes[node_id].get("style", {})
            style["fill"] = color
            graph.nodes[node_id]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    preview = [f"{idx + 1}组({len(component)}):{component[:6]}" for idx, component in enumerate(components[:6])]
    analysis = (
        f"路网{('是' if connected else '不是')}全连通。共检测到 {len(components)} 个{component_name}。"
        f"分组预览：{'；'.join(preview)}。"
        "算法：连通分量分析（有向图为弱连通分量）。选择原因：可直接定位孤立子网络。"
    )
    code = "components = connected_components(G)\nresult = 'components analyzed'"
    return graph, analysis, code


def execute_path_enumeration_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    source_token, target_token = extract_route_endpoints(command)
    if not source_token or not target_token:
        return graph, "请使用“从A到B”或“A->B”的格式查询路径。", "result = 'missing endpoints'"
    source = resolve_node_identifier(graph, source_token)
    target = resolve_node_identifier(graph, target_token)
    if source is None or target is None:
        missing = []
        if source is None:
            missing.append(source_token)
        if target is None:
            missing.append(target_token)
        return graph, f"图中不存在 {', '.join(missing)}", "result = 'node not found'"
    cutoff = min(8, max(2, graph.number_of_nodes() - 1))
    max_paths = 30
    collected_paths = []
    try:
        for path in nx.all_simple_paths(graph, source, target, cutoff=cutoff):
            collected_paths.append(path)
            if len(collected_paths) >= max_paths:
                break
    except nx.NetworkXNoPath:
        return graph, "起点与终点之间不存在可达路径。", "result = 'no path'"
    if not collected_paths:
        return graph, "起点与终点之间不存在可达路径。", "result = 'no path'"
    highlight_nodes = set()
    for path in collected_paths:
        highlight_nodes.update(path)
    for node_id in graph.nodes():
        style = graph.nodes[node_id].get("style", {})
        style["fill"] = "#ff4d4f" if node_id in highlight_nodes else "#69c0ff"
        graph.nodes[node_id]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    preview = []
    for idx, path in enumerate(collected_paths[:8], start=1):
        preview.append(f"{idx}. {' -> '.join(path)}")
    truncated_note = "（结果已截断）" if len(collected_paths) >= max_paths else ""
    analysis = (
        f"从节点{source}到节点{target}共找到 {len(collected_paths)} 条简单路径{truncated_note}："
        + "；".join(preview)
    )
    code = "paths = nx.all_simple_paths(G, source, target)\nresult = 'path enumeration computed'"
    return graph, analysis, code


def execute_reachability_query(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，请先创建图。", "result = 'graph is empty'"
    source_token = extract_reachability_source(command)
    if not source_token:
        return graph, "请指定起点，例如：从节点1出发可以到达哪些点。", "result = 'missing source'"
    source = resolve_node_identifier(graph, source_token)
    if source is None:
        return graph, f"图中不存在 {source_token}", "result = 'source not found'"
    step_map = nx.single_source_shortest_path_length(graph, source)
    reachable_nodes = sorted(step_map.keys(), key=lambda node: (step_map[node], str(node)))
    reachable_set = set(reachable_nodes)
    for node_id in graph.nodes():
        style = graph.nodes[node_id].get("style", {})
        style["fill"] = "#ff4d4f" if node_id in reachable_set else "#69c0ff"
        graph.nodes[node_id]["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    preview = [f"{node}(最少{step_map[node]}步)" for node in reachable_nodes[:15]]
    analysis = (
        f"从节点{source}出发可达 {len(reachable_nodes)} 个节点。"
        f"算法：BFS。选择原因：需要最少经过步数的可达性分析，BFS可在线性复杂度下得到最短步数。"
        f"结果预览：{'；'.join(preview)}"
    )
    code = "steps = nx.single_source_shortest_path_length(G, source)\nresult = 'reachability computed'"
    return graph, analysis, code


def execute_delete_nodes_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_nodes() == 0:
        return graph, "当前图为空，无法删除节点。", "result = 'graph empty'"
    tokens = extract_node_tokens_for_delete(command)
    if not tokens:
        return graph, "请指定要删除的节点，例如：删除节点2 或 删除节点 2,3。", "result = 'invalid delete node'"
    removed = []
    missing = []
    for token in tokens:
        node_id = resolve_node_identifier(graph, token)
        if node_id is None:
            missing.append(token)
            continue
        if node_id in graph.nodes:
            graph.remove_node(node_id)
            removed.append(node_id)
    if not removed:
        return graph, f"未找到可删除节点：{', '.join(missing)}。", "result = 'node not found'"
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = f"已删除节点：{', '.join(removed)}。当前节点 {graph.number_of_nodes()}，边 {graph.number_of_edges()}。"
    if missing:
        analysis += f" 未找到：{', '.join(missing)}。"
    code = "G.remove_nodes_from([...])\nresult = 'nodes deleted'"
    return graph, analysis, code


def execute_delete_edges_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_edges() == 0:
        return graph, "当前图中没有边，无法删除。", "result = 'no edges'"
    pairs = extract_edge_pairs_for_delete(command)
    if not pairs:
        return graph, "请指定要删除的边，例如：删除边 2-10 或 删除边 节点2->节点10。", "result = 'invalid delete edge'"
    removed = []
    missing = []
    for left_token, right_token in pairs:
        left = resolve_node_identifier(graph, left_token)
        right = resolve_node_identifier(graph, right_token)
        if left is None or right is None:
            missing.append(f"{left_token}-{right_token}")
            continue
        if graph.has_edge(left, right):
            graph.remove_edge(left, right)
            removed.append(f"{left}->{right}" if graph.is_directed() else f"{left}-{right}")
        elif not graph.is_directed() and graph.has_edge(right, left):
            graph.remove_edge(right, left)
            removed.append(f"{right}-{left}")
        else:
            missing.append(f"{left_token}-{right_token}")
    if not removed:
        return graph, f"未找到可删除边：{', '.join(missing)}。", "result = 'edge not found'"
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = f"已删除边：{', '.join(removed)}。当前节点 {graph.number_of_nodes()}，边 {graph.number_of_edges()}。"
    if missing:
        analysis += f" 未找到：{', '.join(missing)}。"
    code = "G.remove_edge(u, v)\nresult = 'edges deleted'"
    return graph, analysis, code


def execute_set_edge_weight_command(command: str, graph: nx.Graph) -> Tuple[nx.Graph, str, str]:
    if graph.number_of_edges() == 0:
        return graph, "当前图中没有边，无法设置权重。", "result = 'no edges'"
    left_token, right_token, metric_key, metric_value = extract_edge_weight_update(command)
    if not left_token or not right_token or metric_key is None or metric_value is None:
        return graph, "请使用“设置边 3-5 权重为 -2”或“设置边 3->5 距离为 -2”的格式。", "result = 'invalid edge weight command'"
    left = resolve_node_identifier(graph, left_token)
    right = resolve_node_identifier(graph, right_token)
    if left is None or right is None:
        missing = []
        if left is None:
            missing.append(left_token)
        if right is None:
            missing.append(right_token)
        return graph, f"图中不存在 {', '.join(missing)}", "result = 'node not found'"
    target_u = left
    target_v = right
    if not graph.has_edge(target_u, target_v):
        if not graph.is_directed() and graph.has_edge(target_v, target_u):
            target_u, target_v = target_v, target_u
        else:
            return graph, f"边 {left}-{right} 不存在。", "result = 'edge not found'"
    edge_attrs = graph[target_u][target_v]
    edge_attrs[metric_key] = float(metric_value)
    style = edge_attrs.get("style", {})
    style[metric_key] = float(metric_value)
    edge_attrs["style"] = style
    if metric_key == "distance":
        edge_attrs["weight"] = float(metric_value)
        style["weight"] = float(metric_value)
        edge_attrs["style"] = style
    normalize_sizes(graph)
    ensure_node_positions(graph)
    analysis = f"已将边 {target_u}{'->' if graph.is_directed() else '-'}{target_v} 的 {metric_key} 设置为 {float(metric_value):.2f}。"
    code = "G[u][v][metric] = value\nresult = 'edge weight updated'"
    return graph, analysis, code


def extract_node_tokens_for_delete(command: str) -> list[str]:
    matched = re.search(r"删除(?:节点|点)\s*[:：]?\s*(.+)", command)
    if not matched:
        return []
    segment = re.split(r"(?:并且|然后|并|。)", matched.group(1).strip())[0]
    raw_tokens = re.split(r"[、,，;；\s]+", segment)
    tokens = []
    for raw in raw_tokens:
        token = sanitize_node_token(raw)
        if token:
            tokens.append(token)
    return tokens


def extract_edge_pairs_for_delete(command: str) -> list[tuple[str, str]]:
    matched = re.search(r"删除边\s*[:：]?\s*(.+)", command)
    if not matched:
        return []
    segment = re.split(r"(?:并且|然后|并|。)", matched.group(1).strip())[0]
    pair_pattern = re.compile(r"([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*(?:->|—>|=>|-|—|到)\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)")
    pairs = pair_pattern.findall(segment)
    parsed = []
    for left, right in pairs:
        left_token = sanitize_node_token(left)
        right_token = sanitize_node_token(right)
        if left_token and right_token:
            parsed.append((left_token, right_token))
    return parsed


def extract_edge_weight_update(command: str) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[float]]:
    edge_pattern = re.compile(
        r"(?:设置|修改)\s*边\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*(?:->|—>|=>|-|—|到)\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)"
    )
    metric_pattern = re.compile(r"(权重|距离|时间|费用)\s*(?:为|=)?\s*(-?\d+(?:\.\d+)?)")
    edge_match = edge_pattern.search(command)
    metric_match = metric_pattern.search(command)
    if not edge_match or not metric_match:
        return None, None, None, None
    left = sanitize_node_token(edge_match.group(1))
    right = sanitize_node_token(edge_match.group(2))
    metric_name = metric_match.group(1)
    metric_value = float(metric_match.group(2))
    if metric_name == "权重":
        metric_key = "weight"
    elif metric_name == "距离":
        metric_key = "distance"
    elif metric_name == "时间":
        metric_key = "time"
    else:
        metric_key = "cost"
    return left, right, metric_key, metric_value


def extract_route_endpoints(command: str) -> Tuple[Optional[str], Optional[str]]:
    patterns = [
        r"从\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*(?:到|至|去|前往|->|→)\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)",
        r"([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*(?:到|至|去|前往|->|→)\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)",
    ]
    for pattern in patterns:
        matched = re.search(pattern, command)
        if matched:
            return sanitize_node_token(matched.group(1)), sanitize_node_token(matched.group(2))
    return None, None


def extract_reachability_source(command: str) -> Optional[str]:
    patterns = [
        r"从\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*出发",
        r"([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*出发",
        r"起点\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)",
    ]
    for pattern in patterns:
        matched = re.search(pattern, command)
        if matched:
            return sanitize_node_token(matched.group(1))
    return None


def sanitize_node_token(token: str) -> str:
    value = (token or "").strip()
    value = re.split(r"(最快|最省|最短|路径|路线|是多少|吗|呢|并且|然后|一共|共有|几种|几条|哪些|，|,|。)", value)[0].strip()
    value = value.rstrip("的").strip()
    if value.startswith("节点") and len(value) > 2:
        value = value[2:].strip()
    return value


def resolve_node_identifier(graph: nx.Graph, token: str) -> Optional[str]:
    normalized = sanitize_node_token(token)
    if normalized in graph.nodes:
        return normalized
    label_token = f"节点{normalized}"
    for node_id, attrs in graph.nodes(data=True):
        label = str(attrs.get("label") or "").strip()
        if label == label_token or label == normalized:
            return str(node_id)
    return None


def extract_metric_key(command: str) -> str:
    if any(token in command for token in ["最快", "时间", "耗时"]):
        return "time"
    if any(token in command for token in ["最省", "费用", "花费", "省钱"]):
        return "cost"
    if any(token in command for token in ["最短", "距离", "路程"]):
        return "distance"
    return "weight"


def get_metric_value(edge_attrs: dict, metric: str) -> float:
    if edge_attrs.get(metric) is not None:
        return float(edge_attrs[metric])
    style = edge_attrs.get("style") or {}
    if style.get(metric) is not None:
        return float(style[metric])
    if metric == "distance" and edge_attrs.get("weight") is not None:
        return float(edge_attrs["weight"])
    if edge_attrs.get("weight") is not None:
        return float(edge_attrs["weight"])
    return 1.0


def graph_has_metric_values(graph: nx.Graph, metric: str) -> bool:
    for _, _, attrs in graph.edges(data=True):
        if attrs.get(metric) is not None:
            return True
        style = attrs.get("style") or {}
        if style.get(metric) is not None:
            return True
    return False


def detect_available_metrics(graph: nx.Graph) -> list[str]:
    metrics: list[str] = []
    for key in ["distance", "time", "cost", "toll", "weight"]:
        if key == "weight":
            if any(attrs.get("weight") is not None for _, _, attrs in graph.edges(data=True)):
                metrics.append(key)
            continue
        if graph_has_metric_values(graph, key):
            metrics.append(key)
    return metrics


def graph_has_negative_metric(graph: nx.Graph, metric: str) -> bool:
    for _, _, attrs in graph.edges(data=True):
        if get_metric_value(attrs, metric) < 0:
            return True
    return False
