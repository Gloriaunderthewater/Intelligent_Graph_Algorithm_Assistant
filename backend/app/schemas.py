from typing import Any, Optional, Union

from pydantic import BaseModel, Field


class NodeData(BaseModel):
    id: Union[str, int]
    label: Optional[str] = None
    size: Optional[float] = None
    style: Optional[dict[str, Any]] = None
    x: Optional[float] = None
    y: Optional[float] = None


class EdgeData(BaseModel):
    source: Union[str, int]
    target: Union[str, int]
    weight: Optional[float] = None
    style: Optional[dict[str, Any]] = None


class GraphData(BaseModel):
    nodes: list[NodeData] = Field(default_factory=list)
    edges: list[EdgeData] = Field(default_factory=list)
    directed: bool = False


class ExecuteRequest(BaseModel):
    command: str
    context_graph: Optional[GraphData] = None


class ExecuteData(BaseModel):
    graph_data: GraphData
    analysis: str
    code_snippet: str
    engine: str
    fallback_reason: Optional[str] = None
    duration: Optional[float] = None
    model_name: Optional[str] = None


class ExecuteResponse(BaseModel):
    code: int
    message: str
    data: ExecuteData


class ImportGraphRequest(BaseModel):
    format: str = "edge_list_csv"
    content: str
    directed: bool = False
    weighted: bool = False
    delimiter: str = ","
    has_header: bool = True
    source_col: str = "source"
    target_col: str = "target"
    weight_col: str = "weight"


class GraphImportSummary(BaseModel):
    node_count: int
    edge_count: int
    directed: bool


class ImportGraphData(BaseModel):
    graph_data: GraphData
    summary: GraphImportSummary
    warnings: list[str] = Field(default_factory=list)


class ImportGraphResponse(BaseModel):
    code: int
    message: str
    data: ImportGraphData


class CompareSnapshotsRequest(BaseModel):
    before_graph: GraphData
    after_graph: GraphData


class CompareSnapshotsData(BaseModel):
    result: dict[str, Any]


class CompareSnapshotsResponse(BaseModel):
    code: int
    message: str
    data: CompareSnapshotsData
