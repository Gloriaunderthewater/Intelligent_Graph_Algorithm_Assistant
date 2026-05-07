const API_BASE = "/api/v1";

const resolveErrorMessage = async (response, fallback) => {
  const raw = await response.text();
  if (!raw) {
    return fallback;
  }
  try {
    const parsed = JSON.parse(raw);
    return parsed?.detail || parsed?.message || fallback;
  } catch {
    return raw || fallback;
  }
};

export async function executeGraphCommand(command, contextGraph) {
  const response = await fetch(`${API_BASE}/graph/execute`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      command,
      context_graph: contextGraph,
    }),
  });
  if (!response.ok) {
    const message = await response.text();
    throw new Error(message || "请求失败");
  }
  const result = await response.json();
  if (result.code !== 200) {
    throw new Error(result.message || "操作失败");
  }
  return result;
}

export async function importGraphData(payload) {
  const response = await fetch(`${API_BASE}/graph/import`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const message = await resolveErrorMessage(response, "导入失败");
    throw new Error(message);
  }
  const result = await response.json();
  if (result.code !== 200) {
    throw new Error(result.message || "导入失败");
  }
  return result;
}

export async function compareSnapshots(beforeGraph, afterGraph) {
  const response = await fetch(`${API_BASE}/graph/compare`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      before_graph: beforeGraph,
      after_graph: afterGraph,
    }),
  });
  if (!response.ok) {
    const message = await resolveErrorMessage(response, "对比失败");
    throw new Error(message);
  }
  const result = await response.json();
  if (result.code !== 200) {
    throw new Error(result.message || "对比失败");
  }
  return result;
}
