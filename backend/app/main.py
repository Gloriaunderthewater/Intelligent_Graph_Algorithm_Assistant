from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .graph_compare import compare_graphs
from .graph_importer import import_graph_from_text
from .graph_runtime import execute_command, graph_data_to_nx, llm_runtime_status, nx_to_graph_data
from .schemas import (
    CompareSnapshotsData,
    CompareSnapshotsRequest,
    CompareSnapshotsResponse,
    ExecuteData,
    ExecuteRequest,
    ExecuteResponse,
    GraphImportSummary,
    ImportGraphData,
    ImportGraphRequest,
    ImportGraphResponse,
)

app = FastAPI(title="LLM Graph Algorithm Assistant", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, object]:
    return {"status": "ok", "llm": llm_runtime_status()}


@app.post("/api/v1/graph/execute", response_model=ExecuteResponse)
def execute_graph_command(payload: ExecuteRequest) -> ExecuteResponse:
    graph = graph_data_to_nx(payload.context_graph)
    (
        updated_graph,
        analysis,
        code_snippet,
        engine,
        fallback_reason,
        duration,
        model_name,
    ) = execute_command(payload.command, graph)
    graph_data = nx_to_graph_data(updated_graph)
    return ExecuteResponse(
        code=200,
        message="success",
        data=ExecuteData(
            graph_data=graph_data,
            analysis=analysis,
            code_snippet=code_snippet,
            engine=engine,
            fallback_reason=fallback_reason,
            duration=duration,
            model_name=model_name,
        ),
    )


@app.post("/api/v1/graph/import", response_model=ImportGraphResponse)
def import_graph(payload: ImportGraphRequest) -> ImportGraphResponse:
    try:
        graph_data, summary, warnings = import_graph_from_text(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ImportGraphResponse(
        code=200,
        message="success",
        data=ImportGraphData(
            graph_data=graph_data,
            summary=GraphImportSummary(**summary),
            warnings=warnings,
        ),
    )


@app.post("/api/v1/graph/compare", response_model=CompareSnapshotsResponse)
def compare_snapshots(payload: CompareSnapshotsRequest) -> CompareSnapshotsResponse:
    before_graph = graph_data_to_nx(payload.before_graph)
    after_graph = graph_data_to_nx(payload.after_graph)
    result = compare_graphs(before_graph, after_graph)
    return CompareSnapshotsResponse(
        code=200,
        message="success",
        data=CompareSnapshotsData(result=result),
    )
