import csv
from io import StringIO
from typing import Tuple

import networkx as nx

from .graph_runtime import ensure_node_positions, normalize_sizes, nx_to_graph_data
from .schemas import GraphData, ImportGraphRequest


def import_graph_from_text(payload: ImportGraphRequest) -> Tuple[GraphData, dict[str, object], list[str]]:
    normalized_format = (payload.format or "edge_list_csv").strip().lower()
    if normalized_format == "edge_list_csv":
        graph, warnings = parse_edge_list_csv(payload)
    elif normalized_format == "adjacency_matrix":
        graph, warnings = parse_adjacency_matrix(payload)
    else:
        raise ValueError(f"不支持的导入格式: {payload.format}")
    normalize_sizes(graph)
    ensure_node_positions(graph, force_all=True)
    graph_data = nx_to_graph_data(graph)
    summary = {
        "node_count": graph.number_of_nodes(),
        "edge_count": graph.number_of_edges(),
        "directed": graph.is_directed(),
    }
    return graph_data, summary, warnings


def parse_edge_list_csv(payload: ImportGraphRequest) -> Tuple[nx.Graph, list[str]]:
    graph = nx.DiGraph() if payload.directed else nx.Graph()
    warnings: list[str] = []
    content = (payload.content or "").strip()
    if not content:
        raise ValueError("导入内容为空")
    delimiter = payload.delimiter or ","
    stream = StringIO(content)
    if payload.has_header:
        reader = csv.DictReader(stream, delimiter=delimiter)
        if not reader.fieldnames:
            raise ValueError("CSV 表头为空")
        for line_no, row in enumerate(reader, start=2):
            source = (row.get(payload.source_col) or "").strip()
            target = (row.get(payload.target_col) or "").strip()
            if not source or not target:
                warnings.append(f"第 {line_no} 行 source/target 为空，已跳过")
                continue
            attrs = {}
            weight_text = (row.get(payload.weight_col) or "").strip()
            if payload.weighted and weight_text:
                try:
                    attrs["weight"] = float(weight_text)
                except ValueError:
                    warnings.append(f"第 {line_no} 行 weight 非数字，已忽略权重")
            style = {}
            distance_text = (row.get("distance") or row.get("距离") or "").strip()
            time_text = (row.get("time") or row.get("时间") or "").strip()
            cost_text = (row.get("cost") or row.get("费用") or row.get("price") or "").strip()
            toll_text = (row.get("toll") or row.get("收费") or "").strip().lower()
            if distance_text:
                try:
                    distance_value = float(distance_text)
                    attrs["distance"] = distance_value
                    style["distance"] = distance_value
                except ValueError:
                    warnings.append(f"第 {line_no} 行 distance 非数字，已忽略")
            if time_text:
                try:
                    time_value = float(time_text)
                    attrs["time"] = time_value
                    style["time"] = time_value
                except ValueError:
                    warnings.append(f"第 {line_no} 行 time 非数字，已忽略")
            if cost_text:
                try:
                    cost_value = float(cost_text)
                    attrs["cost"] = cost_value
                    style["cost"] = cost_value
                except ValueError:
                    warnings.append(f"第 {line_no} 行 cost 非数字，已忽略")
            if toll_text:
                style["toll"] = toll_text in {"1", "true", "yes", "y", "收费"}
            if style:
                attrs["style"] = style
            if attrs.get("weight") is None and attrs.get("distance") is not None:
                attrs["weight"] = attrs["distance"]
            graph.add_edge(source, target, **attrs)
    else:
        reader = csv.reader(stream, delimiter=delimiter)
        for line_no, row in enumerate(reader, start=1):
            if len(row) < 2:
                warnings.append(f"第 {line_no} 行列数不足2，已跳过")
                continue
            source = (row[0] or "").strip()
            target = (row[1] or "").strip()
            if not source or not target:
                warnings.append(f"第 {line_no} 行 source/target 为空，已跳过")
                continue
            attrs = {}
            if payload.weighted and len(row) >= 3:
                weight_text = (row[2] or "").strip()
                if weight_text:
                    try:
                        attrs["weight"] = float(weight_text)
                    except ValueError:
                        warnings.append(f"第 {line_no} 行 weight 非数字，已忽略权重")
            graph.add_edge(source, target, **attrs)
    if graph.number_of_nodes() == 0:
        raise ValueError("未解析到有效节点，请检查导入内容")
    return graph, warnings


def parse_adjacency_matrix(payload: ImportGraphRequest) -> Tuple[nx.Graph, list[str]]:
    graph = nx.DiGraph() if payload.directed else nx.Graph()
    warnings: list[str] = []
    content = (payload.content or "").strip()
    if not content:
        raise ValueError("导入内容为空")
    delimiter = payload.delimiter or ","
    rows = [row for row in csv.reader(StringIO(content), delimiter=delimiter) if any(cell.strip() for cell in row)]
    if not rows:
        raise ValueError("邻接矩阵为空")
    if payload.has_header:
        header = [cell.strip() for cell in rows[0][1:]]
        if not header:
            raise ValueError("邻接矩阵表头为空")
        matrix_rows = rows[1:]
        node_labels = []
        matrix_values = []
        for idx, row in enumerate(matrix_rows, start=2):
            if len(row) < 2:
                warnings.append(f"第 {idx} 行数据不足，已跳过")
                continue
            node_labels.append((row[0] or "").strip() or f"N{idx-1}")
            matrix_values.append([cell.strip() for cell in row[1:]])
        col_labels = header
    else:
        size = len(rows)
        node_labels = [str(i + 1) for i in range(size)]
        col_labels = node_labels
        matrix_values = [[cell.strip() for cell in row] for row in rows]
    if len(matrix_values) != len(node_labels):
        raise ValueError("邻接矩阵行数与节点标签不一致")
    for row_idx, values in enumerate(matrix_values):
        if len(values) != len(col_labels):
            raise ValueError("邻接矩阵不是规则矩阵")
        source = node_labels[row_idx]
        for col_idx, value_text in enumerate(values):
            if not value_text:
                continue
            try:
                value = float(value_text)
            except ValueError:
                warnings.append(f"第 {row_idx + 1} 行第 {col_idx + 1} 列非数字，已跳过")
                continue
            if value == 0:
                continue
            target = col_labels[col_idx]
            if not payload.directed and col_idx <= row_idx:
                continue
            attrs = {}
            if payload.weighted:
                attrs["weight"] = value
            graph.add_edge(source, target, **attrs)
    if graph.number_of_nodes() == 0:
        for label in node_labels:
            graph.add_node(label)
    return graph, warnings
