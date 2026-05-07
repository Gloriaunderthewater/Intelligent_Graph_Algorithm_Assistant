<script setup>
import { Promotion } from "@element-plus/icons-vue";
import MarkdownIt from "markdown-it";
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import GraphCanvas from "./components/GraphCanvas.vue";
import {
  compareSnapshots,
  executeGraphCommand,
  importGraphData,
} from "./services/api";

const md = new MarkdownIt({
  breaks: true,
  linkify: true,
});
const defaultFenceRender =
  md.renderer.rules.fence ||
  ((tokens, idx, options, env, self) => self.renderToken(tokens, idx, options));
md.renderer.rules.fence = (tokens, idx, options, env, self) => {
  const codeHtml = defaultFenceRender(tokens, idx, options, env, self);
  return `<div class="code-block">${codeHtml}<button class="copy-code-btn" type="button">复制</button></div>`;
};
const loading = ref(false);
const command = ref("");
const graphData = ref({
  nodes: [],
  edges: [],
  directed: false,
});
const chatHistory = ref([]);
const devMode = ref(false);
const importDialogVisible = ref(false);
const importLoading = ref(false);
const addNodeDialogVisible = ref(false);
const addEdgeDialogVisible = ref(false);
const deleteNodeDialogVisible = ref(false);
const pendingDeleteNode = ref(null);
const deleteEdgeDialogVisible = ref(false);
const pendingDeleteEdge = ref(null);
const nodeEditDialogVisible = ref(false);
const pendingEditNode = ref(null);
const edgeEditDialogVisible = ref(false);
const pendingEditEdge = ref(null);
const nodeEditForm = ref({
  label: "",
});
const edgeEditForm = ref({
  distance: 1,
  time: 1,
  cost: 1,
  toll: 0,
});
const comparePanelVisible = ref(false);
const compareLoading = ref(false);
const compareBaseSnapshotId = ref("");
const compareResult = ref(null);
const compareDiffTab = ref("nodeChanges");
const addNodeForm = ref({
  label: "",
});
const addEdgeForm = ref({
  source: "",
  target: "",
  mode: "traffic",
  weight: 1,
  distance: 1,
  time: 1,
  cost: 1,
  toll: 0,
  customKey: "",
  customValue: 1,
});
const importForm = ref({
  format: "edge_list_csv",
  content: "",
  directed: false,
  weighted: false,
  delimiter: ",",
  has_header: true,
  source_col: "source",
  target_col: "target",
  weight_col: "weight",
});
const chatStreamRef = ref(null);
const pageRootRef = ref(null);
const chatPanelWidth = ref(520);
const resizing = ref(false);
const snapshots = ref({});
const snapshotOrder = ref([]);
const activeSnapshotId = ref(null);
const replayVersion = ref(0);
const storageKey = "llm_graph_workspace";
const storageVersion = 2;
const conversations = ref([]);
const activeConversationId = ref("");
const minChatWidth = 360;
const maxChatRatio = 0.72;
const maxSnapshotCount = 50;
const maxHistoryCount = 200;
const undoStack = ref([]);
const redoStack = ref([]);
const defaultGraphState = () => ({ nodes: [], edges: [], directed: false });
const historySidebarVisible = ref(true);

const scrollToBottom = () => {
  nextTick(() => {
    if (chatStreamRef.value) {
      chatStreamRef.value.scrollTop = chatStreamRef.value.scrollHeight;
    }
  });
};

const copyCodeFromEvent = async (event) => {
  const trigger = event.target.closest(".copy-code-btn");
  if (!trigger) {
    return;
  }
  const block = trigger.closest(".code-block");
  const codeNode = block?.querySelector("code");
  if (!codeNode) {
    return;
  }
  try {
    await navigator.clipboard.writeText(codeNode.innerText || "");
    const original = trigger.textContent || "复制";
    trigger.textContent = "已复制";
    window.setTimeout(() => {
      trigger.textContent = original;
    }, 1200);
  } catch {
    trigger.textContent = "复制失败";
    window.setTimeout(() => {
      trigger.textContent = "复制";
    }, 1200);
  }
};

const formatFallbackReason = (reason) => {
  if (reason.includes("LLM disabled")) return "未配置模型，使用规则引擎";
  if (reason.includes("not defined") || reason.includes("import"))
    return "生成代码依赖缺失，自动降级";
  return "模型执行异常，自动降级";
};

const normalizeStyleObject = (style) => {
  if (!style || typeof style !== "object" || Array.isArray(style)) {
    return {};
  }
  const normalized = {};
  Object.entries(style).forEach(([key, value]) => {
    const valueType = typeof value;
    if (
      value == null ||
      valueType === "string" ||
      valueType === "number" ||
      valueType === "boolean"
    ) {
      normalized[key] = value;
    }
  });
  return normalized;
};

const normalizeGraphData = (raw) => {
  const nodes = Array.isArray(raw?.nodes)
    ? raw.nodes.map((node) => ({
        id: String(node?.id ?? ""),
        label: node?.label != null ? String(node.label) : undefined,
        size: Number.isFinite(Number(node?.size))
          ? Number(node.size)
          : undefined,
        x: Number.isFinite(Number(node?.x)) ? Number(node.x) : undefined,
        y: Number.isFinite(Number(node?.y)) ? Number(node.y) : undefined,
        style: normalizeStyleObject(node?.style),
      }))
    : [];
  const edges = Array.isArray(raw?.edges)
    ? raw.edges.map((edge) => ({
        source: String(edge?.source ?? ""),
        target: String(edge?.target ?? ""),
        weight: Number.isFinite(Number(edge?.weight))
          ? Number(edge.weight)
          : undefined,
        style: normalizeStyleObject(edge?.style),
      }))
    : [];
  return {
    nodes,
    edges,
    directed: !!raw?.directed,
  };
};

const cloneGraphData = (data) => {
  if (typeof structuredClone === "function") {
    try {
      return structuredClone(normalizeGraphData(data));
    } catch {
      return normalizeGraphData(data);
    }
  }
  return normalizeGraphData(data);
};

const preserveNodePositions = (nextGraph, referenceGraph) => {
  const next = cloneGraphData(nextGraph);
  const getNodePosition = (node) => {
    const x = Number(node?.x);
    const y = Number(node?.y);
    if (Number.isFinite(x) && Number.isFinite(y)) {
      return { x, y };
    }
    const sx = Number(node?.style?.x);
    const sy = Number(node?.style?.y);
    if (Number.isFinite(sx) && Number.isFinite(sy)) {
      return { x: sx, y: sy };
    }
    return null;
  };
  const referenceNodes = new Map();
  (referenceGraph?.nodes || []).forEach((node) => {
    const id = String(node.id);
    const position = getNodePosition(node);
    if (position) {
      referenceNodes.set(id, position);
    }
  });
  next.nodes = (next.nodes || []).map((node) => {
    const refPos = referenceNodes.get(String(node.id));
    const ownPos = getNodePosition(node);
    const finalPos = refPos || ownPos;
    if (!finalPos) {
      return node;
    }
    return {
      ...node,
      x: finalPos.x,
      y: finalPos.y,
      style: {
        ...(node.style || {}),
        x: finalPos.x,
        y: finalPos.y,
      },
    };
  });
  return next;
};

class GraphStateCommand {
  constructor(beforeState, afterState, description, applyState) {
    this.beforeState = cloneGraphData(beforeState);
    this.afterState = cloneGraphData(afterState);
    this.description = description || "graph edit";
    this.applyState = applyState;
  }

  execute() {
    this.applyState(this.afterState);
  }

  undo() {
    this.applyState(this.beforeState);
  }
}

const createSnapshotId = () =>
  `snapshot_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`;

const getGraphSummary = (graph) => {
  const nodes = graph?.nodes || [];
  const edges = graph?.edges || [];
  return {
    nodeCount: nodes.length,
    edgeCount: edges.length,
  };
};

const appendSnapshot = (graph) => {
  const snapshotId = createSnapshotId();
  snapshots.value[snapshotId] = cloneGraphData(graph);
  snapshotOrder.value.push(snapshotId);
  if (snapshotOrder.value.length > maxSnapshotCount) {
    const removedId = snapshotOrder.value.shift();
    if (removedId) {
      delete snapshots.value[removedId];
    }
  }
  return snapshotId;
};

const activateSnapshot = (snapshotId) => {
  const target = snapshots.value[snapshotId];
  if (!target) {
    return;
  }
  activeSnapshotId.value = snapshotId;
  graphData.value = cloneGraphData(target);
  replayVersion.value += 1;
  syncGraphResize();
};

const applyGraphStateWithoutHistory = (state) => {
  const normalized = cloneGraphData(state);
  graphData.value = normalized;
  const snapshotId = appendSnapshot(normalized);
  activeSnapshotId.value = snapshotId;
  saveWorkspace();
  syncGraphResize();
};

const executeAndRecordCommand = (commandObj) => {
  commandObj.execute();
  undoStack.value.push(commandObj);
  if (undoStack.value.length > maxHistoryCount) {
    undoStack.value.shift();
  }
  redoStack.value = [];
};

const handleGraphEdit = (payload) => {
  if (!payload?.before || !payload?.after) {
    return;
  }
  const commandObj = new GraphStateCommand(
    payload.before,
    payload.after,
    payload.description,
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
};

const undoGraphEdit = () => {
  const commandObj = undoStack.value.pop();
  if (!commandObj) {
    return;
  }
  commandObj.undo();
  redoStack.value.push(commandObj);
};

const redoGraphEdit = () => {
  const commandObj = redoStack.value.pop();
  if (!commandObj) {
    return;
  }
  commandObj.execute();
  undoStack.value.push(commandObj);
};

const handleGlobalShortcut = (event) => {
  const isInputTarget =
    event.target instanceof HTMLElement &&
    (event.target.tagName === "INPUT" ||
      event.target.tagName === "TEXTAREA" ||
      event.target.isContentEditable);
  if (!event.ctrlKey && !event.metaKey) {
    return;
  }
  if (event.key.toLowerCase() === "z" && !event.shiftKey) {
    event.preventDefault();
    if (!isInputTarget || undoStack.value.length > 0) {
      undoGraphEdit();
    }
    return;
  }
  if (
    event.key.toLowerCase() === "y" ||
    (event.key.toLowerCase() === "z" && event.shiftKey)
  ) {
    event.preventDefault();
    if (!isInputTarget || redoStack.value.length > 0) {
      redoGraphEdit();
    }
  }
};

const canUndo = computed(() => undoStack.value.length > 0);
const canRedo = computed(() => redoStack.value.length > 0);
const graphNodeOptions = computed(() =>
  (graphData.value?.nodes || []).map((node) => ({
    value: String(node.id),
    label: node.label || String(node.id),
  })),
);

const updateDirectedByCommand = (directed) => {
  const before = cloneGraphData(graphData.value);
  const after = cloneGraphData(graphData.value);
  after.directed = !!directed;
  after.edges = (after.edges || []).map((edge) => {
    const style = { ...(edge.style || {}) };
    if (!style.endArrowLocked) {
      style.endArrow = !!directed;
    }
    return {
      ...edge,
      style,
    };
  });
  const commandObj = new GraphStateCommand(
    before,
    after,
    directed ? "set directed" : "set undirected",
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
};

const createNodeIdForGraph = (graph) => {
  const used = new Set((graph?.nodes || []).map((node) => String(node.id)));
  let seq = (graph?.nodes || []).length + 1;
  while (used.has(`N${seq}`)) {
    seq += 1;
  }
  return `N${seq}`;
};

const openAddNodeDialog = () => {
  addNodeForm.value = { label: "" };
  addNodeDialogVisible.value = true;
};

const openAddEdgeDialog = () => {
  const options = graphNodeOptions.value;
  if (options.length < 2) {
    window.alert("请先至少创建两个节点，再新增连线。");
    return;
  }
  addEdgeForm.value = {
    source: options[0].value,
    target: options[1].value,
    mode: "traffic",
    weight: 1,
    distance: 1,
    time: 1,
    cost: 1,
    toll: 0,
    customKey: "",
    customValue: 1,
  };
  addEdgeDialogVisible.value = true;
};

const submitAddNode = () => {
  const label = (addNodeForm.value.label || "").trim();
  if (!label) {
    window.alert("请输入节点名称。");
    return;
  }
  const duplicated = (graphData.value?.nodes || []).some(
    (node) => (node.label || String(node.id)).trim() === label,
  );
  if (duplicated) {
    window.alert("节点名称在当前图中需唯一。");
    return;
  }
  const before = cloneGraphData(graphData.value);
  const after = cloneGraphData(graphData.value);
  const nodeId = createNodeIdForGraph(after);
  const count = Math.max(1, after.nodes.length + 1);
  const radius = Math.max(180, 32 * count);
  const angle = (Math.PI * 2 * (count - 1)) / count;
  const x = Math.cos(angle) * radius;
  const y = Math.sin(angle) * radius;
  after.nodes.push({
    id: nodeId,
    label,
    x,
    y,
    size: 24,
    style: {},
  });
  const commandObj = new GraphStateCommand(
    before,
    after,
    "add node by panel",
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
  addNodeDialogVisible.value = false;
};

const submitAddEdge = () => {
  const source = String(addEdgeForm.value.source || "").trim();
  const target = String(addEdgeForm.value.target || "").trim();
  if (!source || !target) {
    window.alert("请选择起点和终点节点。");
    return;
  }
  if (source === target) {
    window.alert("起点和终点不能相同。");
    return;
  }
  const before = cloneGraphData(graphData.value);
  const after = cloneGraphData(graphData.value);
  const isDirected = !!after.directed;
  const exists = after.edges.some(
    (edge) =>
      (String(edge.source) === source && String(edge.target) === target) ||
      (!isDirected &&
        String(edge.source) === target &&
        String(edge.target) === source),
  );
  if (exists) {
    window.alert("该连线已存在。");
    return;
  }
  const distance = Number(addEdgeForm.value.distance);
  const time = Number(addEdgeForm.value.time);
  const cost = Number(addEdgeForm.value.cost);
  const toll = Number(addEdgeForm.value.toll);
  const weight = Number(addEdgeForm.value.weight);
  const customValue = Number(addEdgeForm.value.customValue);
  const mode = String(addEdgeForm.value.mode || "traffic");
  const customKey = String(addEdgeForm.value.customKey || "").trim();
  if (mode === "custom" && !customKey) {
    window.alert("请先填写自定义字段名。");
    return;
  }
  const safeDistance = Number.isFinite(distance) ? distance : 1;
  const safeTime = Number.isFinite(time) ? time : 1;
  const safeCost = Number.isFinite(cost) ? cost : 1;
  const safeToll = Number.isFinite(toll) ? toll : 0;
  const safeWeight = Number.isFinite(weight) ? weight : 1;
  const safeCustomValue = Number.isFinite(customValue) ? customValue : 1;
  const style = {
    endArrow: isDirected,
  };
  const edgePayload = {
    source,
    target,
    style,
  };
  if (mode === "weight") {
    edgePayload.weight = safeWeight;
    style.weight = safeWeight;
  }
  if (mode === "traffic") {
    edgePayload.weight = safeDistance;
    style.distance = safeDistance;
    style.time = safeTime;
    style.cost = safeCost;
    style.toll = safeToll;
    style.weight = safeDistance;
  }
  if (mode === "custom" && customKey) {
    style[customKey] = safeCustomValue;
  }
  after.edges.push(edgePayload);
  const commandObj = new GraphStateCommand(
    before,
    after,
    "add edge by panel",
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
  addEdgeDialogVisible.value = false;
};

const handleEdgeDeleteRequest = (payload) => {
  if (!payload) {
    return;
  }
  pendingDeleteEdge.value = {
    edgeKey: payload.edgeKey,
    edgeIndex: payload.edgeIndex,
    source: String(payload.source || ""),
    target: String(payload.target || ""),
    sourceLabel: payload.sourceLabel || String(payload.source || ""),
    targetLabel: payload.targetLabel || String(payload.target || ""),
  };
  deleteEdgeDialogVisible.value = true;
};

const closeDeleteEdgeDialog = () => {
  deleteEdgeDialogVisible.value = false;
  pendingDeleteEdge.value = null;
};

const submitDeleteEdge = () => {
  const payload = pendingDeleteEdge.value;
  if (!payload) {
    return;
  }
  const before = cloneGraphData(graphData.value);
  const after = cloneGraphData(graphData.value);
  let removeIndex = -1;
  if (
    Number.isInteger(payload.edgeIndex) &&
    payload.edgeIndex >= 0 &&
    payload.edgeIndex < after.edges.length
  ) {
    const candidate = after.edges[payload.edgeIndex];
    if (
      String(candidate.source) === String(payload.source) &&
      String(candidate.target) === String(payload.target)
    ) {
      removeIndex = payload.edgeIndex;
    }
  }
  if (removeIndex < 0) {
    removeIndex = after.edges.findIndex(
      (edge) =>
        String(edge.source) === String(payload.source) &&
        String(edge.target) === String(payload.target),
    );
  }
  if (removeIndex < 0 && !after.directed) {
    removeIndex = after.edges.findIndex(
      (edge) =>
        String(edge.source) === String(payload.target) &&
        String(edge.target) === String(payload.source),
    );
  }
  if (removeIndex < 0) {
    closeDeleteEdgeDialog();
    return;
  }
  after.edges.splice(removeIndex, 1);
  const commandObj = new GraphStateCommand(
    before,
    after,
    "delete edge by dialog",
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
  closeDeleteEdgeDialog();
};

const handleNodeDeleteRequest = (payload) => {
  if (!payload?.nodeId) {
    return;
  }
  const affectedEdges = Array.isArray(payload.affectedEdges)
    ? payload.affectedEdges
    : [];
  pendingDeleteNode.value = {
    nodeId: String(payload.nodeId),
    nodeLabel: payload.nodeLabel || String(payload.nodeId),
    affectedEdges,
    affectedTexts: affectedEdges.map(
      (edge) => `${edge.sourceLabel}→${edge.targetLabel}`,
    ),
  };
  deleteNodeDialogVisible.value = true;
};

const closeDeleteNodeDialog = () => {
  deleteNodeDialogVisible.value = false;
  pendingDeleteNode.value = null;
};

const submitDeleteNode = () => {
  const payload = pendingDeleteNode.value;
  if (!payload?.nodeId) {
    return;
  }
  const before = cloneGraphData(graphData.value);
  const after = cloneGraphData(graphData.value);
  const targetId = String(payload.nodeId);
  after.nodes = after.nodes.filter((node) => String(node.id) !== targetId);
  after.edges = after.edges.filter(
    (edge) =>
      String(edge.source) !== targetId && String(edge.target) !== targetId,
  );
  const commandObj = new GraphStateCommand(
    before,
    after,
    "delete node by dialog",
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
  closeDeleteNodeDialog();
};

const handleNodeEditRequest = (payload) => {
  if (!payload?.nodeId) {
    return;
  }
  pendingEditNode.value = {
    nodeId: String(payload.nodeId),
    nodeLabel: payload.nodeLabel || String(payload.nodeId),
  };
  nodeEditForm.value = {
    label: payload.nodeLabel || String(payload.nodeId),
  };
  nodeEditDialogVisible.value = true;
};

const closeNodeEditDialog = () => {
  nodeEditDialogVisible.value = false;
  pendingEditNode.value = null;
};

const submitNodeEdit = () => {
  const payload = pendingEditNode.value;
  if (!payload) {
    return;
  }
  const nextLabel = (nodeEditForm.value.label || "").trim();
  if (!nextLabel) {
    window.alert("节点名称不能为空。");
    return;
  }
  const before = cloneGraphData(graphData.value);
  const after = cloneGraphData(graphData.value);
  const node = after.nodes.find(
    (item) => String(item.id) === String(payload.nodeId),
  );
  if (!node) {
    closeNodeEditDialog();
    return;
  }
  node.label = nextLabel;
  const commandObj = new GraphStateCommand(
    before,
    after,
    "rename node by dialog",
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
  closeNodeEditDialog();
};

const handleEdgeEditRequest = (payload) => {
  if (!payload?.source || !payload?.target) {
    return;
  }
  pendingEditEdge.value = {
    edgeKey: payload.edgeKey,
    edgeIndex: payload.edgeIndex,
    source: String(payload.source),
    target: String(payload.target),
    sourceLabel: payload.sourceLabel || String(payload.source),
    targetLabel: payload.targetLabel || String(payload.target),
  };
  edgeEditForm.value = {
    distance: Number.isFinite(Number(payload.distance))
      ? Number(payload.distance)
      : 1,
    time: Number.isFinite(Number(payload.time)) ? Number(payload.time) : 1,
    cost: Number.isFinite(Number(payload.cost)) ? Number(payload.cost) : 1,
    toll: Number.isFinite(Number(payload.toll)) ? Number(payload.toll) : 0,
  };
  edgeEditDialogVisible.value = true;
};

const closeEdgeEditDialog = () => {
  edgeEditDialogVisible.value = false;
  pendingEditEdge.value = null;
};

const submitEdgeEdit = () => {
  const payload = pendingEditEdge.value;
  if (!payload) {
    return;
  }
  const before = cloneGraphData(graphData.value);
  const after = cloneGraphData(graphData.value);
  let editIndex = -1;
  if (
    Number.isInteger(payload.edgeIndex) &&
    payload.edgeIndex >= 0 &&
    payload.edgeIndex < after.edges.length
  ) {
    const candidate = after.edges[payload.edgeIndex];
    if (
      String(candidate.source) === String(payload.source) &&
      String(candidate.target) === String(payload.target)
    ) {
      editIndex = payload.edgeIndex;
    }
  }
  if (editIndex < 0) {
    editIndex = after.edges.findIndex(
      (edge) =>
        String(edge.source) === String(payload.source) &&
        String(edge.target) === String(payload.target),
    );
  }
  if (editIndex < 0 && !after.directed) {
    editIndex = after.edges.findIndex(
      (edge) =>
        String(edge.source) === String(payload.target) &&
        String(edge.target) === String(payload.source),
    );
  }
  if (editIndex < 0) {
    closeEdgeEditDialog();
    return;
  }
  const edge = after.edges[editIndex];
  const style = { ...(edge.style || {}) };
  const distance = Number(edgeEditForm.value.distance);
  const time = Number(edgeEditForm.value.time);
  const cost = Number(edgeEditForm.value.cost);
  const toll = Number(edgeEditForm.value.toll);
  const safeDistance = Number.isFinite(distance) ? distance : 1;
  const safeTime = Number.isFinite(time) ? time : 1;
  const safeCost = Number.isFinite(cost) ? cost : 1;
  const safeToll = Number.isFinite(toll) ? toll : 0;
  edge.weight = safeDistance;
  style.distance = safeDistance;
  style.time = safeTime;
  style.cost = safeCost;
  style.toll = safeToll;
  style.weight = safeDistance;
  edge.style = style;
  const commandObj = new GraphStateCommand(
    before,
    after,
    "edit edge by dialog",
    applyGraphStateWithoutHistory,
  );
  executeAndRecordCommand(commandObj);
  closeEdgeEditDialog();
};

const analysisHtml = computed(() => {
  return chatHistory.value.map((item) => ({
    ...item,
    html: item.role === "assistant" ? md.render(item.content) : "",
    showReason: item.showReason || false,
    engine: item.engine || null,
    fallbackReason: item.fallbackReason || null,
    duration: item.duration || null,
    modelName: item.modelName || null,
    snapshotId: item.snapshotId || null,
    nodeCount: item.nodeCount ?? null,
    edgeCount: item.edgeCount ?? null,
    canReplay: !!item.snapshotId && !!snapshots.value[item.snapshotId],
    isActiveSnapshot:
      !!item.snapshotId && item.snapshotId === activeSnapshotId.value,
  }));
});

const activeSnapshotIndex = computed(() =>
  snapshotOrder.value.findIndex((id) => id === activeSnapshotId.value),
);

const canGoPrevSnapshot = computed(() => activeSnapshotIndex.value > 0);
const canGoNextSnapshot = computed(
  () =>
    activeSnapshotIndex.value >= 0 &&
    activeSnapshotIndex.value < snapshotOrder.value.length - 1,
);

const snapshotStatusText = computed(() => {
  if (snapshotOrder.value.length === 0 || activeSnapshotIndex.value < 0) {
    return "暂无快照";
  }
  return `快照 ${activeSnapshotIndex.value + 1}/${snapshotOrder.value.length}`;
});

const snapshotCompareOptions = computed(() =>
  snapshotOrder.value
    .filter((id) => id !== activeSnapshotId.value)
    .map((id, index) => {
      const item = snapshots.value[id];
      return {
        value: id,
        label: `快照 ${index + 1} · 节点${item?.nodes?.length || 0} 边${item?.edges?.length || 0}`,
      };
    }),
);

const openComparePanel = () => {
  compareResult.value = null;
  compareDiffTab.value = "nodeChanges";
  const first = snapshotCompareOptions.value[0];
  compareBaseSnapshotId.value = first?.value || "";
  comparePanelVisible.value = true;
};

const startSnapshotCompare = async () => {
  if (!compareBaseSnapshotId.value) {
    window.alert("请选择用于对比的历史快照。");
    return;
  }
  const beforeGraph = snapshots.value[compareBaseSnapshotId.value];
  const afterGraph = graphData.value;
  if (!beforeGraph || !afterGraph) {
    window.alert("快照数据不存在，无法对比。");
    return;
  }
  compareLoading.value = true;
  try {
    const result = await compareSnapshots(beforeGraph, afterGraph);
    compareResult.value = result.data.result;
  } catch (error) {
    window.alert(error?.message || "实验对比失败");
  } finally {
    compareLoading.value = false;
  }
};

const compareColorClass = (color) => {
  if (color === "green") {
    return "cmp-green";
  }
  if (color === "red") {
    return "cmp-red";
  }
  return "cmp-blue";
};

const createWorkspacePayload = () => ({
  chat_history: chatHistory.value,
  current_snapshot: graphData.value,
  snapshots: snapshots.value,
  snapshot_order: snapshotOrder.value,
  active_snapshot_id: activeSnapshotId.value,
});

const normalizeWorkspacePayload = (workspace) => {
  const normalizedSnapshots = {};
  Object.entries(workspace?.snapshots || {}).forEach(([id, graph]) => {
    normalizedSnapshots[id] = cloneGraphData(graph);
  });
  const normalizedOrder = (
    workspace?.snapshot_order || Object.keys(normalizedSnapshots)
  ).filter((id) => !!normalizedSnapshots[id]);
  const lastSnapshotId =
    normalizedOrder.length > 0
      ? normalizedOrder[normalizedOrder.length - 1]
      : null;
  const normalizedActiveId = lastSnapshotId;
  const baseGraph = cloneGraphData(
    workspace?.current_snapshot || defaultGraphState(),
  );
  const finalGraph =
    normalizedActiveId && normalizedSnapshots[normalizedActiveId]
      ? cloneGraphData(normalizedSnapshots[normalizedActiveId])
      : baseGraph;
  const normalizedHistory = (workspace?.chat_history || []).map((item) => ({
    ...item,
    showReason: false,
    graphSnapshot: undefined,
  }));
  return {
    chat_history: normalizedHistory,
    current_snapshot: finalGraph,
    snapshots: normalizedSnapshots,
    snapshot_order: normalizedOrder,
    active_snapshot_id: normalizedActiveId,
  };
};

const generateConversationTitle = (history, fallback = "新对话") => {
  const firstUser = (history || []).find((item) => item.role === "user");
  if (!firstUser?.content) {
    return fallback;
  }
  const text = String(firstUser.content).trim();
  if (!text) {
    return fallback;
  }
  return text.length > 14 ? `${text.slice(0, 14)}…` : text;
};

const conversationItems = computed(() =>
  conversations.value
    .slice()
    .sort((a, b) => Number(b.updated_at || 0) - Number(a.updated_at || 0))
    .map((item) => {
      const workspace = normalizeWorkspacePayload(item.workspace || {});
      return {
        ...item,
        title: item.title || "新对话",
        nodeCount: workspace.current_snapshot?.nodes?.length || 0,
        edgeCount: workspace.current_snapshot?.edges?.length || 0,
        updatedText: new Date(
          Number(item.updated_at || Date.now()),
        ).toLocaleString(),
      };
    }),
);

const syncActiveConversationWorkspace = () => {
  if (!activeConversationId.value) {
    return;
  }
  const now = Date.now();
  conversations.value = conversations.value.map((item) => {
    if (item.id !== activeConversationId.value) {
      return item;
    }
    return {
      ...item,
      title: generateConversationTitle(
        chatHistory.value,
        item.title || "新对话",
      ),
      updated_at: now,
      workspace: createWorkspacePayload(),
    };
  });
};

const applyWorkspacePayload = (workspace) => {
  const normalized = normalizeWorkspacePayload(workspace);
  snapshots.value = normalized.snapshots;
  snapshotOrder.value = normalized.snapshot_order;
  activeSnapshotId.value = normalized.active_snapshot_id;
  graphData.value = cloneGraphData(normalized.current_snapshot);
  chatHistory.value = normalized.chat_history;
  undoStack.value = [];
  redoStack.value = [];
  replayVersion.value += 1;
  scrollToBottom();
  syncGraphResize();
};

const goPrevSnapshot = () => {
  if (!canGoPrevSnapshot.value) {
    return;
  }
  const prevId = snapshotOrder.value[activeSnapshotIndex.value - 1];
  if (prevId) {
    activateSnapshot(prevId);
  }
};

const goNextSnapshot = () => {
  if (!canGoNextSnapshot.value) {
    return;
  }
  const nextId = snapshotOrder.value[activeSnapshotIndex.value + 1];
  if (nextId) {
    activateSnapshot(nextId);
  }
};

const saveWorkspace = () => {
  syncActiveConversationWorkspace();
  localStorage.setItem(
    storageKey,
    JSON.stringify({
      version: storageVersion,
      active_conversation_id: activeConversationId.value,
      conversations: conversations.value,
    }),
  );
};

const bootstrapConversation = (workspace, title = "新对话") => {
  const now = Date.now();
  return {
    id: `conv_${now}_${Math.random().toString(16).slice(2, 6)}`,
    title,
    updated_at: now,
    workspace: normalizeWorkspacePayload(workspace || {}),
  };
};

const createNewConversation = () => {
  syncActiveConversationWorkspace();
  const conversation = bootstrapConversation(
    {
      chat_history: [],
      current_snapshot: defaultGraphState(),
      snapshots: {},
      snapshot_order: [],
      active_snapshot_id: null,
    },
    "新对话",
  );
  conversations.value.unshift(conversation);
  activeConversationId.value = conversation.id;
  applyWorkspacePayload(conversation.workspace);
  saveWorkspace();
};

const switchConversation = (conversationId) => {
  if (!conversationId || conversationId === activeConversationId.value) {
    return;
  }
  syncActiveConversationWorkspace();
  const target = conversations.value.find((item) => item.id === conversationId);
  if (!target) {
    return;
  }
  activeConversationId.value = target.id;
  applyWorkspacePayload(target.workspace);
  saveWorkspace();
};

const toggleHistorySidebar = () => {
  historySidebarVisible.value = !historySidebarVisible.value;
  nextTick(() => {
    syncGraphResize();
  });
};

const restoreWorkspace = () => {
  const raw = localStorage.getItem(storageKey);
  if (!raw) {
    const initial = bootstrapConversation(
      {
        chat_history: [],
        current_snapshot: defaultGraphState(),
        snapshots: {},
        snapshot_order: [],
        active_snapshot_id: null,
      },
      "新对话",
    );
    conversations.value = [initial];
    activeConversationId.value = initial.id;
    applyWorkspacePayload(initial.workspace);
    saveWorkspace();
    return;
  }
  try {
    const parsed = JSON.parse(raw);
    if (
      Number(parsed?.version) === storageVersion &&
      Array.isArray(parsed?.conversations)
    ) {
      conversations.value = parsed.conversations.map((item) => ({
        ...item,
        workspace: normalizeWorkspacePayload(item.workspace || {}),
      }));
      const target =
        conversations.value.find(
          (item) => item.id === parsed.active_conversation_id,
        ) || conversations.value[0];
      if (!target) {
        throw new Error("conversation list empty");
      }
      activeConversationId.value = target.id;
      applyWorkspacePayload(target.workspace);
      return;
    }
    const migrated = bootstrapConversation(
      {
        chat_history: parsed.chat_history || [],
        current_snapshot: parsed.current_snapshot || defaultGraphState(),
        snapshots: parsed.snapshots || {},
        snapshot_order: parsed.snapshot_order || [],
        active_snapshot_id: parsed.active_snapshot_id || null,
      },
      "历史对话",
    );
    conversations.value = [migrated];
    activeConversationId.value = migrated.id;
    applyWorkspacePayload(migrated.workspace);
    saveWorkspace();
  } catch {
    const fallback = bootstrapConversation(
      {
        chat_history: [],
        current_snapshot: defaultGraphState(),
        snapshots: {},
        snapshot_order: [],
        active_snapshot_id: null,
      },
      "新对话",
    );
    conversations.value = [fallback];
    activeConversationId.value = fallback.id;
    applyWorkspacePayload(fallback.workspace);
    saveWorkspace();
  }
};

const submitCommand = async () => {
  const text = command.value.trim();
  if (!text || loading.value) {
    return;
  }
  loading.value = true;
  chatHistory.value.push({
    id: `msg_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`,
    role: "user",
    content: text,
    createdAt: Date.now(),
  });
  command.value = "";
  scrollToBottom();
  try {
    const response = await executeGraphCommand(text, graphData.value);
    const graphPayload = preserveNodePositions(
      response.data.graph_data,
      graphData.value,
    );
    const snapshotId = appendSnapshot(graphPayload);
    activeSnapshotId.value = snapshotId;
    graphData.value = cloneGraphData(graphPayload);
    const summary = getGraphSummary(graphPayload);
    chatHistory.value.push({
      id: `msg_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`,
      role: "assistant",
      content: response.data.analysis,
      engine: response.data.engine,
      fallbackReason: response.data.fallback_reason,
      duration: response.data.duration,
      modelName: response.data.model_name,
      snapshotId,
      nodeCount: summary.nodeCount,
      edgeCount: summary.edgeCount,
      createdAt: Date.now(),
      showReason: false,
    });
    saveWorkspace();
    scrollToBottom();
  } catch (error) {
    chatHistory.value.push({
      role: "assistant",
      content: `请求失败：${error.message || "未知错误"}`,
    });
    scrollToBottom();
  } finally {
    loading.value = false;
    scrollToBottom();
  }
};

const quickActions = [
  { label: "生成随机图", command: "帮我生成一个包含10个节点的随机社交网络" },
  { label: "生成无标度图", command: "生成一个20个节点的无标度网络" },
  {
    label: "生成小世界图",
    command: "生成一个20个节点的小世界网络，重连概率20%",
  },
  { label: "标红关键节点", command: "请计算中介中心性最高的节点并标红" },
  { label: "删除最短路径", command: "删除图中最长的一条最短路径上的节点" },
];

const handleQuickAction = (cmd) => {
  command.value = cmd;
  submitCommand();
};

const handleAssistantMessageClick = (item) => {
  if (!item?.snapshotId) {
    return;
  }
  activateSnapshot(item.snapshotId);
};

const syncGraphResize = () => {
  window.dispatchEvent(new Event("resize"));
};

const clampChatWidth = (value, totalWidth) => {
  const maxWidth = Math.max(
    minChatWidth,
    Math.floor(totalWidth * maxChatRatio),
  );
  return Math.min(Math.max(value, minChatWidth), maxWidth);
};

const handleDividerDrag = (event) => {
  if (!resizing.value || !pageRootRef.value) {
    return;
  }
  const rect = pageRootRef.value.getBoundingClientRect();
  const targetWidth = event.clientX - rect.left;
  chatPanelWidth.value = clampChatWidth(targetWidth, rect.width);
  syncGraphResize();
};

const stopResize = () => {
  if (!resizing.value) {
    return;
  }
  resizing.value = false;
  document.body.style.cursor = "";
  document.body.style.userSelect = "";
  window.removeEventListener("mousemove", handleDividerDrag);
  window.removeEventListener("mouseup", stopResize);
  syncGraphResize();
};

const startResize = () => {
  resizing.value = true;
  document.body.style.cursor = "col-resize";
  document.body.style.userSelect = "none";
  window.addEventListener("mousemove", handleDividerDrag);
  window.addEventListener("mouseup", stopResize);
};

const clearGraph = () => {
  graphData.value = { nodes: [], edges: [], directed: false };
  snapshots.value = {};
  snapshotOrder.value = [];
  activeSnapshotId.value = null;
  replayVersion.value = 0;
  undoStack.value = [];
  redoStack.value = [];
  saveWorkspace();
};

const openImportDialog = () => {
  importDialogVisible.value = true;
};

const resetImportForm = () => {
  importForm.value = {
    format: "edge_list_csv",
    content: "",
    directed: false,
    weighted: false,
    delimiter: ",",
    has_header: true,
    source_col: "source",
    target_col: "target",
    weight_col: "weight",
  };
};

const handleImportFile = async (event) => {
  const file = event.target.files?.[0];
  if (!file) {
    return;
  }
  const text = await file.text();
  importForm.value.content = text;
  event.target.value = "";
};

const submitImportGraph = async () => {
  const content = (importForm.value.content || "").trim();
  if (!content || importLoading.value) {
    return;
  }
  importLoading.value = true;
  try {
    const result = await importGraphData({
      ...importForm.value,
      content,
    });
    const importedGraph = result.data.graph_data;
    const snapshotId = appendSnapshot(importedGraph);
    activeSnapshotId.value = snapshotId;
    graphData.value = cloneGraphData(importedGraph);
    const summary = result.data.summary;
    const warnings = result.data.warnings || [];
    const warningText =
      warnings.length > 0 ? `\n\n注意：${warnings.join("；")}` : "";
    chatHistory.value.push({
      id: `msg_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`,
      role: "assistant",
      content:
        `导入成功：节点 ${summary.node_count}，边 ${summary.edge_count}，` +
        `${summary.directed ? "有向图" : "无向图"}。` +
        warningText,
      engine: "rule",
      snapshotId,
      nodeCount: summary.node_count,
      edgeCount: summary.edge_count,
      createdAt: Date.now(),
      showReason: false,
    });
    saveWorkspace();
    importDialogVisible.value = false;
    resetImportForm();
    scrollToBottom();
  } catch (error) {
    chatHistory.value.push({
      id: `msg_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`,
      role: "assistant",
      content: `导入失败：${error.message || "未知错误"}`,
      createdAt: Date.now(),
      showReason: false,
    });
    scrollToBottom();
  } finally {
    importLoading.value = false;
  }
};

const resetConversation = () => {
  graphData.value = { nodes: [], edges: [], directed: false };
  chatHistory.value = [];
  snapshots.value = {};
  snapshotOrder.value = [];
  activeSnapshotId.value = null;
  replayVersion.value = 0;
  undoStack.value = [];
  redoStack.value = [];
  saveWorkspace();
};

const exportState = () => {
  const content = JSON.stringify(
    {
      chat_history: chatHistory.value,
      current_snapshot: graphData.value,
    },
    null,
    2,
  );
  const blob = new Blob([content], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "llm-graph-workspace.json";
  link.click();
  URL.revokeObjectURL(url);
};

onMounted(() => {
  restoreWorkspace();
  syncGraphResize();
  chatStreamRef.value?.addEventListener("click", copyCodeFromEvent);
  window.addEventListener("keydown", handleGlobalShortcut);
});

onBeforeUnmount(() => {
  stopResize();
  chatStreamRef.value?.removeEventListener("click", copyCodeFromEvent);
  window.removeEventListener("keydown", handleGlobalShortcut);
});
</script>

<template>
  <div ref="pageRootRef" class="page-root">
    <section class="chat-panel" :style="{ width: `${chatPanelWidth}px` }">
      <div class="chat-shell">
        <aside
          class="history-sidebar"
          :class="{ collapsed: !historySidebarVisible }"
        >
          <div class="history-title">图算法助手</div>
          <el-button
            class="history-new-btn"
            type="primary"
            plain
            @click="createNewConversation"
            >+ 新建对话</el-button
          >
          <div class="history-list">
            <button
              v-for="item in conversationItems"
              :key="item.id"
              type="button"
              class="history-item"
              :class="{ active: item.id === activeConversationId }"
              @click="switchConversation(item.id)"
            >
              <div class="history-item-title">{{ item.title }}</div>
              <div class="history-item-meta">
                节点 {{ item.nodeCount }} · 边 {{ item.edgeCount }}
              </div>
              <div class="history-item-time">{{ item.updatedText }}</div>
            </button>
          </div>
        </aside>
        <div class="chat-main">
          <div class="chat-header-row">
            <div class="chat-header">基于大模型的图算法助手</div>
            <el-button class="history-toggle-btn" @click="toggleHistorySidebar">
              ☰
            </el-button>
          </div>
          <div class="chat-actions">
            <el-button size="small" @click="clearGraph">清空画布</el-button>
            <el-button size="small" @click="resetConversation"
              >重置对话</el-button
            >
            <el-button size="small" @click="openImportDialog"
              >导入图数据</el-button
            >
            <el-button size="small" type="primary" plain @click="exportState"
              >导出状态</el-button
            >
            <el-switch
              v-model="devMode"
              active-text="调试模式"
              size="small"
              style="margin-left: 8px"
            />
          </div>
          <div class="chat-stream" ref="chatStreamRef">
            <div v-if="chatHistory.length === 0" class="empty-state">
              <div class="empty-title">
                欢迎使用图算法助手，有什么我能帮您的吗？
              </div>
              <div class="quick-actions">
                <el-button
                  v-for="action in quickActions"
                  :key="action.label"
                  size="small"
                  plain
                  @click="handleQuickAction(action.command)"
                >
                  {{ action.label }}
                </el-button>
              </div>
            </div>
            <div
              v-for="(item, index) in analysisHtml"
              :key="index"
              class="message-item"
              :class="item.role"
            >
              <div
                v-if="item.role === 'user'"
                class="message-content user-bubble-wrap"
              >
                <div class="user-bubble">
                  {{ item.content }}
                </div>
              </div>
              <div
                v-else
                class="message-content assistant-bubble"
                :class="{
                  clickable: item.canReplay,
                  active: item.isActiveSnapshot,
                }"
                @click.capture="handleAssistantMessageClick(item)"
              >
                <div class="assistant-content">
                  <div class="markdown-body">
                    <div v-html="item.html"></div>
                    <div
                      v-if="devMode && item.engine"
                      class="engine-meta"
                      :class="item.engine"
                    >
                      <span class="engine-tag">{{
                        item.engine === "llm" ? "LLM" : "RULE"
                      }}</span>
                      <span v-if="item.engine === 'llm'" class="llm-info">
                        {{ item.modelName || "Unknown Model" }} | 耗时
                        {{ item.duration }}s
                      </span>
                      <span v-if="item.fallbackReason" class="fallback-info">
                        <span
                          class="fallback-trigger"
                          @click="item.showReason = !item.showReason"
                        >
                          {{ item.showReason ? "收起原因" : "查看降级原因" }}
                        </span>
                        <div v-if="item.showReason" class="fallback-detail">
                          {{ item.fallbackReason }}
                        </div>
                      </span>
                    </div>
                  </div>
                  <div v-if="item.canReplay" class="snapshot-meta">
                    <span>节点 {{ item.nodeCount ?? 0 }}</span>
                    <span>边 {{ item.edgeCount ?? 0 }}</span>
                    <span>点击回放</span>
                  </div>
                </div>
              </div>
            </div>
            <div v-if="loading" class="message-item assistant">
              <div class="message-content assistant-bubble">
                <div class="assistant-content">
                  <div class="typing-indicator">
                    <span></span><span></span><span></span>
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div class="chat-input-zone">
            <div class="chat-input-wrapper">
              <el-input
                v-model="command"
                class="chat-input-field"
                type="textarea"
                :rows="1"
                autosize
                resize="none"
                placeholder="输入指令，例如：生成随机图"
                @keydown.enter.exact.prevent="submitCommand"
              />
              <el-button
                class="send-btn"
                type="primary"
                circle
                :loading="loading"
                @click="submitCommand"
              >
                <el-icon><Promotion /></el-icon>
              </el-button>
            </div>
            <div class="input-hint">Enter 发送 · Shift + Enter 换行</div>
          </div>
        </div>
      </div>
    </section>
    <div
      class="drag-divider"
      :class="{ active: resizing }"
      @mousedown="startResize"
    ></div>
    <section class="graph-panel">
      <div class="graph-toolbar">
        <span class="graph-toolbar-status">{{ snapshotStatusText }}</span>
        <div class="graph-toolbar-actions">
          <el-switch
            :model-value="graphData.directed"
            size="small"
            inline-prompt
            active-text="有向"
            inactive-text="无向"
            @change="updateDirectedByCommand"
          />
          <el-button
            text
            size="small"
            :disabled="!canUndo"
            @click="undoGraphEdit"
            >撤销</el-button
          >
          <el-button
            text
            size="small"
            :disabled="!canRedo"
            @click="redoGraphEdit"
            >重做</el-button
          >
          <el-button
            text
            size="small"
            :disabled="!canGoPrevSnapshot"
            @click="goPrevSnapshot"
          >
            上一版本
          </el-button>
          <el-button
            text
            size="small"
            :disabled="!canGoNextSnapshot"
            @click="goNextSnapshot"
          >
            下一版本
          </el-button>
        </div>
      </div>
      <div class="graph-side-tools">
        <el-button
          class="graph-side-btn"
          type="primary"
          plain
          @click="openAddNodeDialog"
          >新增节点</el-button
        >
        <el-button
          class="graph-side-btn"
          type="primary"
          plain
          @click="openAddEdgeDialog"
          >新增连线</el-button
        >
        <el-button
          class="graph-side-btn"
          type="success"
          plain
          @click="openComparePanel"
          >实验对比</el-button
        >
      </div>
      <div class="graph-canvas-wrap">
        <GraphCanvas
          :graph-data="graphData"
          :replay-version="replayVersion"
          @graph-edit="handleGraphEdit"
          @node-delete-request="handleNodeDeleteRequest"
          @edge-delete-request="handleEdgeDeleteRequest"
          @node-edit-request="handleNodeEditRequest"
          @edge-edit-request="handleEdgeEditRequest"
        />
      </div>
    </section>
  </div>
  <el-drawer
    v-model="comparePanelVisible"
    size="620px"
    title="快照对比分析"
    class="compare-drawer"
  >
    <div class="compare-panel">
      <div class="compare-head">
        <div class="compare-head-left">
          <label>对比快照</label>
          <el-select
            v-model="compareBaseSnapshotId"
            placeholder="请选择历史快照"
            class="compare-select"
          >
            <el-option
              v-for="item in snapshotCompareOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </div>
        <el-button
          type="primary"
          :loading="compareLoading"
          @click="startSnapshotCompare"
          >开始对比</el-button
        >
      </div>
      <div v-if="compareResult" class="compare-content">
        <div class="compare-summary">
          <div class="compare-summary-card">
            <div>历史快照</div>
            <div>
              节点 {{ compareResult.summary.before.nodeCount }}，边
              {{ compareResult.summary.before.edgeCount }}
            </div>
          </div>
          <div class="compare-summary-card active">
            <div>当前状态</div>
            <div>
              节点 {{ compareResult.summary.after.nodeCount }}，边
              {{ compareResult.summary.after.edgeCount }}
            </div>
          </div>
        </div>
        <div class="compare-section">
          <h4>结构指标</h4>
          <div class="metric-grid">
            <div
              v-for="item in compareResult.structureMetrics"
              :key="`s-${item.label}`"
              class="metric-card"
              :class="compareColorClass(item.color)"
            >
              <div class="metric-title">{{ item.label }}</div>
              <div class="metric-value">{{ item.old }} → {{ item.new }}</div>
            </div>
          </div>
        </div>
        <div class="compare-section">
          <h4>连通性分析</h4>
          <div class="metric-grid">
            <div
              v-for="item in compareResult.connectivityMetrics"
              :key="`c-${item.label}`"
              class="metric-card"
              :class="compareColorClass(item.color)"
            >
              <div class="metric-title">{{ item.label }}</div>
              <div class="metric-value">{{ item.old }} → {{ item.new }}</div>
            </div>
          </div>
        </div>
        <div class="compare-section">
          <h4>路径效率</h4>
          <div class="metric-grid">
            <div
              v-for="item in compareResult.pathMetrics"
              :key="`p-${item.label}`"
              class="metric-card"
              :class="compareColorClass(item.color)"
            >
              <div class="metric-title">{{ item.label }}</div>
              <div class="metric-value">{{ item.old }} → {{ item.new }}</div>
            </div>
          </div>
          <div class="path-verdict">
            {{ compareResult.summary.pathVerdict }}
          </div>
        </div>
        <div class="compare-section">
          <h4>介数中心性 Top5 变化</h4>
          <div class="centrality-list">
            <div
              v-for="item in compareResult.centralityTop5"
              :key="`b-${item.nodeId}`"
              class="centrality-row"
            >
              <div class="centrality-meta">
                <strong>{{ item.label }}</strong>
                <span>{{ item.trend }}</span>
              </div>
              <div class="centrality-bars">
                <div class="bar-line">
                  <span>旧</span>
                  <div class="bar-track">
                    <div
                      class="bar-fill old"
                      :style="{
                        width: `${Math.min(100, item.beforeScore * 100)}%`,
                      }"
                    ></div>
                  </div>
                  <span>{{ item.beforeScore }}</span>
                </div>
                <div class="bar-line">
                  <span>新</span>
                  <div class="bar-track">
                    <div
                      class="bar-fill new"
                      :style="{
                        width: `${Math.min(100, item.afterScore * 100)}%`,
                      }"
                    ></div>
                  </div>
                  <span>{{ item.afterScore }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="compare-section">
          <h4>差异明细</h4>
          <el-tabs v-model="compareDiffTab" class="diff-tabs">
            <el-tab-pane label="节点变化" name="nodeChanges" />
            <el-tab-pane label="连线变化" name="edgeChanges" />
            <el-tab-pane label="权重变化" name="weightChanges" />
          </el-tabs>
          <div v-if="compareDiffTab === 'nodeChanges'" class="diff-list">
            <div
              v-for="(item, index) in compareResult.diff.nodeChanges"
              :key="`n-${index}`"
              class="diff-row"
            >
              <span class="diff-tag">{{ item.type }}</span>
              <span>{{ item.label }}</span>
            </div>
          </div>
          <div v-else-if="compareDiffTab === 'edgeChanges'" class="diff-list">
            <div
              v-for="(item, index) in compareResult.diff.edgeChanges"
              :key="`e-${index}`"
              class="diff-row"
            >
              <span class="diff-tag">{{ item.type }}</span>
              <span>{{ item.source }} → {{ item.target }}</span>
            </div>
          </div>
          <div v-else class="diff-list">
            <div
              v-for="(item, index) in compareResult.diff.weightChanges"
              :key="`w-${index}`"
              class="diff-row weight"
            >
              <span>{{ item.source }} → {{ item.target }}</span>
              <span>{{ JSON.stringify(item.fields) }}</span>
            </div>
          </div>
        </div>
      </div>
      <el-empty
        v-else
        description="请选择一个历史快照并点击开始对比"
        class="compare-empty"
      />
    </div>
  </el-drawer>
  <el-dialog
    v-model="addNodeDialogVisible"
    width="560px"
    class="node-add-dialog"
    destroy-on-close
  >
    <div class="node-add-panel">
      <div class="node-add-header">
        <div class="node-add-icon">⊕</div>
        <div class="node-add-title-wrap">
          <div class="node-add-title-top">新增节点</div>
          <div class="node-add-title-main"></div>
        </div>
      </div>
      <div class="graph-tool-form">
        <label>节点名称 <span class="node-add-required">*</span></label>
        <el-input
          v-model="addNodeForm.label"
          placeholder="请输入节点名称，例如：北京南站"
        />
        <div class="node-add-hint">节点名称在当前图中需唯一</div>
      </div>
    </div>
    <template #footer>
      <el-button @click="addNodeDialogVisible = false">取消</el-button>
      <el-button type="primary" @click="submitAddNode">添加</el-button>
    </template>
  </el-dialog>
  <el-dialog
    v-model="addEdgeDialogVisible"
    width="560px"
    class="add-edge-dialog"
    destroy-on-close
  >
    <div class="node-add-panel">
      <div class="node-add-header">
        <div class="node-add-icon">⤳</div>
        <div class="node-add-title-wrap">
          <div class="node-add-title-top">新增连线</div>
        </div>
      </div>
      <div class="edge-edit-grid">
        <div>
          <label class="edge-add-label"
            >起点 <span class="node-add-required">*</span></label
          >
          <el-select
            v-model="addEdgeForm.source"
            filterable
            placeholder="请选择起点"
          >
            <el-option
              v-for="item in graphNodeOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </div>
        <div>
          <label class="edge-add-label"
            >终点 <span class="node-add-required">*</span></label
          >
          <el-select
            v-model="addEdgeForm.target"
            filterable
            placeholder="请选择终点"
          >
            <el-option
              v-for="item in graphNodeOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </div>
      </div>
      <div class="edge-mode-switch">
        <span class="edge-mode-label">权重模式</span>
        <el-radio-group v-model="addEdgeForm.mode" size="small">
          <el-radio-button label="traffic">交通多权重</el-radio-button>
          <el-radio-button label="weight">单一weight</el-radio-button>
          <el-radio-button label="unweighted">无权连线</el-radio-button>
          <el-radio-button label="custom">自定义字段</el-radio-button>
        </el-radio-group>
      </div>
      <div v-if="addEdgeForm.mode === 'traffic'" class="edge-edit-grid">
        <div>
          <label class="edge-add-option-label">distance (km)</label>
          <el-input-number
            v-model="addEdgeForm.distance"
            :min="-99999"
            :max="99999"
          />
        </div>
        <div>
          <label class="edge-add-option-label">time (min)</label>
          <el-input-number
            v-model="addEdgeForm.time"
            :min="-99999"
            :max="99999"
          />
        </div>
        <div>
          <label class="edge-add-option-label">cost (元)</label>
          <el-input-number
            v-model="addEdgeForm.cost"
            :min="-99999"
            :max="99999"
          />
        </div>
        <div>
          <label class="edge-add-option-label">toll (元)</label>
          <el-input-number
            v-model="addEdgeForm.toll"
            :min="-99999"
            :max="99999"
          />
        </div>
      </div>
      <div v-if="addEdgeForm.mode === 'weight'" class="graph-tool-form">
        <div>
          <label class="edge-add-option-label">weight</label>
          <el-input-number
            v-model="addEdgeForm.weight"
            :min="-99999"
            :max="99999"
          />
        </div>
      </div>
      <div v-if="addEdgeForm.mode === 'custom'" class="edge-edit-grid">
        <div>
          <label class="edge-add-option-label">字段名</label>
          <el-input
            v-model="addEdgeForm.customKey"
            placeholder="例如：risk / reliability"
          />
        </div>
        <div>
          <label class="edge-add-option-label">字段值</label>
          <el-input-number
            v-model="addEdgeForm.customValue"
            :min="-99999"
            :max="99999"
          />
        </div>
      </div>
      <div class="edge-directed-hint">
        <span>有向边（单向通行）</span>
        <el-switch :model-value="graphData.directed" disabled />
      </div>
    </div>
    <template #footer>
      <el-button @click="addEdgeDialogVisible = false">取消</el-button>
      <el-button type="primary" @click="submitAddEdge">添加</el-button>
    </template>
  </el-dialog>
  <el-dialog
    v-model="deleteNodeDialogVisible"
    title="删除节点"
    width="560px"
    destroy-on-close
  >
    <div class="node-delete-panel">
      <div class="node-delete-header">
        <div class="node-delete-icon">🗑</div>
        <div class="node-delete-title-wrap">
          <div class="node-delete-title-top">删除</div>
          <div class="node-delete-title-main">删除节点</div>
        </div>
      </div>
      <div class="edge-delete-chip">
        {{ pendingDeleteNode?.nodeLabel }}
      </div>
      <div class="edge-delete-warning">
        <div>
          将同步删除与该节点关联的
          {{ pendingDeleteNode?.affectedEdges?.length || 0 }}
          条连线，此操作不可撤销。
        </div>
        <div class="node-delete-edge-list">
          {{
            (pendingDeleteNode?.affectedTexts || []).join(" ・ ") || "无关联边"
          }}
        </div>
      </div>
    </div>
    <template #footer>
      <el-button @click="closeDeleteNodeDialog">取消</el-button>
      <el-button type="danger" @click="submitDeleteNode">确认删除</el-button>
    </template>
  </el-dialog>
  <el-dialog
    v-model="deleteEdgeDialogVisible"
    title="删除连线"
    width="520px"
    destroy-on-close
  >
    <div class="edge-delete-panel">
      <div class="edge-delete-chip">
        {{ pendingDeleteEdge?.sourceLabel }} →
        {{ pendingDeleteEdge?.targetLabel }}
      </div>
      <div class="edge-delete-warning">
        <div>
          {{ pendingDeleteEdge?.sourceLabel }} 与
          {{ pendingDeleteEdge?.targetLabel }} 之间的直接连接将断开。
        </div>
        <div>可通过“添加连线”重新建立连接。</div>
      </div>
    </div>
    <template #footer>
      <el-button @click="closeDeleteEdgeDialog">取消</el-button>
      <el-button type="danger" @click="submitDeleteEdge">确认删除</el-button>
    </template>
  </el-dialog>
  <el-dialog
    v-model="nodeEditDialogVisible"
    title="修改节点"
    width="360px"
    destroy-on-close
    class="edit-grid-dialog"
  >
    <div class="edge-delete-panel">
      <div class="edge-delete-chip">
        {{ pendingEditNode?.nodeLabel }}
      </div>
      <div class="graph-tool-form">
        <label>节点名称</label>
        <el-input
          v-model="nodeEditForm.label"
          placeholder="请输入新的节点名称"
        />
      </div>
    </div>
    <template #footer>
      <el-button @click="closeNodeEditDialog">取消</el-button>
      <el-button type="primary" @click="submitNodeEdit">保存</el-button>
    </template>
  </el-dialog>
  <el-dialog
    v-model="edgeEditDialogVisible"
    title="修改连线权重"
    width="560px"
    destroy-on-close
  >
    <div class="edge-delete-panel">
      <div class="edge-delete-chip">
        {{ pendingEditEdge?.sourceLabel }} → {{ pendingEditEdge?.targetLabel }}
      </div>
      <div class="graph-tool-grid">
        <div>
          <label>distance (km)</label>
          <el-input-number
            v-model="edgeEditForm.distance"
            :min="-99999"
            :max="99999"
          />
        </div>
        <div>
          <label>time (min)</label>
          <el-input-number
            v-model="edgeEditForm.time"
            :min="-99999"
            :max="99999"
          />
        </div>
        <div>
          <label>cost (元)</label>
          <el-input-number
            v-model="edgeEditForm.cost"
            :min="-99999"
            :max="99999"
          />
        </div>
        <div>
          <label>toll (元)</label>
          <el-input-number
            v-model="edgeEditForm.toll"
            :min="-99999"
            :max="99999"
          />
        </div>
      </div>
    </div>
    <template #footer>
      <el-button @click="closeEdgeEditDialog">取消</el-button>
      <el-button type="primary" @click="submitEdgeEdit">保存</el-button>
    </template>
  </el-dialog>
  <el-dialog v-model="importDialogVisible" title="导入外部图数据" width="620px">
    <div class="import-form">
      <div class="import-grid">
        <label>格式</label>
        <el-select v-model="importForm.format" size="small">
          <el-option label="边表 CSV / 文本" value="edge_list_csv" />
          <el-option label="邻接矩阵 CSV / 文本" value="adjacency_matrix" />
        </el-select>
      </div>
      <div class="import-grid">
        <label>分隔符</label>
        <el-input v-model="importForm.delimiter" size="small" />
      </div>
      <div class="import-switches">
        <el-switch v-model="importForm.has_header" active-text="包含表头" />
        <el-switch v-model="importForm.directed" active-text="有向图" />
        <el-switch v-model="importForm.weighted" active-text="加权图" />
      </div>
      <div v-if="importForm.format === 'edge_list_csv'" class="import-cols">
        <el-input
          v-model="importForm.source_col"
          size="small"
          placeholder="source 列名"
        />
        <el-input
          v-model="importForm.target_col"
          size="small"
          placeholder="target 列名"
        />
        <el-input
          v-model="importForm.weight_col"
          size="small"
          placeholder="weight 列名"
        />
      </div>
      <textarea
        v-model="importForm.content"
        class="import-textarea"
        placeholder="可直接粘贴 CSV/矩阵文本，或选择本地文件读取"
      ></textarea>
      <input
        type="file"
        accept=".csv,.txt,.tsv,.md"
        @change="handleImportFile"
      />
    </div>
    <template #footer>
      <el-button @click="importDialogVisible = false">取消</el-button>
      <el-button
        type="primary"
        :loading="importLoading"
        @click="submitImportGraph"
        >导入</el-button
      >
    </template>
  </el-dialog>
</template>

<style scoped>
.chat-panel {
  background-color: #fbfaf7;
  display: flex;
  flex-direction: column;
  min-width: 360px;
  height: 100%;
  border-radius: 24px;
  box-shadow: 0 10px 28px rgba(67, 52, 31, 0.09);
  overflow: hidden;
}

.chat-shell {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.history-sidebar {
  width: 236px;
  flex-shrink: 0;
  border-right: 1px solid #ebe3d4;
  background: #f9f6ef;
  padding: 14px 10px 10px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  transition:
    width 0.24s ease,
    padding 0.24s ease,
    opacity 0.2s ease,
    border-color 0.2s ease;
}

.history-sidebar.collapsed {
  width: 0;
  padding: 0;
  opacity: 0;
  border-right-color: transparent;
  pointer-events: none;
  gap: 0;
}

.history-title {
  font-size: 24px;
  line-height: 1.15;
  font-weight: 700;
  color: #27221c;
  padding: 4px 6px 2px;
}

.history-new-btn {
  width: 100%;
  border-radius: 12px;
  height: 40px;
}

.history-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 2px;
}

.history-item {
  border: 1px solid #e6decf;
  border-radius: 12px;
  background: #fffcf6;
  padding: 9px 10px;
  text-align: left;
  color: #3b3227;
  display: flex;
  flex-direction: column;
  gap: 3px;
  cursor: pointer;
}

.history-item:hover {
  border-color: #d6cbb8;
  box-shadow: 0 4px 10px rgba(67, 52, 31, 0.08);
}

.history-item.active {
  border-color: #8fc0ff;
  background: #f5f9ff;
  box-shadow: inset 3px 0 0 #4d9cff;
}

.history-item-title {
  font-size: 14px;
  font-weight: 600;
  line-height: 1.3;
}

.history-item-meta {
  font-size: 12px;
  color: #7b7062;
}

.history-item-time {
  font-size: 11px;
  color: #9a8f80;
}

.chat-main {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.chat-header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 20px 10px;
}

.page-root {
  width: 100%;
  height: 100%;
  display: flex;
  overflow: hidden;
  background-color: #f4f1ea;
  padding: 16px;
  gap: 10px;
  color: #25211c;
}

.drag-divider {
  width: 12px;
  cursor: col-resize;
  position: relative;
  flex-shrink: 0;
  align-self: stretch;
}

.drag-divider::before {
  content: "";
  position: absolute;
  top: 50%;
  left: 50%;
  width: 4px;
  height: 88px;
  transform: translate(-50%, -50%);
  background: #cbc3b5;
  box-shadow: 0 4px 18px rgba(67, 52, 31, 0.18);
  border-radius: 999px;
}

.drag-divider.active::before,
.drag-divider:hover::before {
  background: #b6ad9f;
  box-shadow: 0 6px 20px rgba(67, 52, 31, 0.24);
}

.graph-panel {
  flex: 1;
  min-width: 0;
  height: 100%;
  background-color: #fbfaf7;
  padding: 0;
  display: flex;
  flex-direction: column;
  border-radius: 24px;
  box-shadow: 0 10px 28px rgba(67, 52, 31, 0.09);
  position: relative;
  overflow: hidden;
}

.graph-toolbar {
  height: 52px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 16px;
  padding: 0 12px;
  position: absolute;
  top: 16px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 4;
  border-radius: 999px;
  background: rgba(251, 250, 247, 0.72);
  border: 1px solid rgba(229, 222, 209, 0.9);
  backdrop-filter: blur(12px);
  box-shadow: 0 10px 24px rgba(67, 52, 31, 0.12);
}

.graph-toolbar-status {
  font-size: 12px;
  color: #6f6658;
  min-width: 68px;
  text-align: center;
}

.graph-toolbar-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.graph-toolbar-actions :deep(.el-button) {
  height: 34px;
  border-radius: 17px;
  padding: 0 12px;
  color: #6a6054;
}

.graph-canvas-wrap {
  flex: 1;
  min-height: 0;
  margin: 12px;
  border-radius: 20px;
  overflow: hidden;
  background-color: #fcfbf7;
  background-image: radial-gradient(
    circle,
    rgba(141, 127, 102, 0.22) 1px,
    transparent 1px
  );
  background-size: 30px 30px;
}

.graph-side-tools {
  position: absolute;
  right: 18px;
  top: 110px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 10px;
  border-radius: 16px;
  background: rgba(251, 250, 247, 0.76);
  border: 1px solid rgba(229, 222, 209, 0.9);
  backdrop-filter: blur(10px);
  box-shadow: 0 8px 22px rgba(67, 52, 31, 0.12);
  align-items: center;
}

.graph-side-btn {
  width: 94px;
  height: 38px;
  padding: 0;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.graph-side-btn :deep(span) {
  display: inline-flex;
  width: 100%;
  align-items: center;
  justify-content: center;
  text-align: center;
  line-height: 1;
}

.graph-side-tools :deep(.el-button + .el-button) {
  margin-left: 0;
}

.graph-tool-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.graph-tool-form label {
  font-size: 13px;
  color: #6a6054;
}

.graph-tool-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.edge-edit-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.edge-directed-hint {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border: 1px solid #dfd8cb;
  background: #f6f3ec;
  border-radius: 12px;
  padding: 10px 12px;
  color: #7e7467;
  font-size: 14px;
}

.edge-mode-switch {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.edge-mode-label {
  color: #6a6054;
  font-size: 13px;
}

.edge-mode-switch :deep(.el-radio-group) {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.edge-mode-switch :deep(.el-radio-button__inner) {
  width: 100%;
}

:deep(.add-edge-dialog) {
  border-radius: 14px !important;
  background-color: #f5f0e8;
}

:deep(.add-edge-dialog .el-dialog__header) {
  border-bottom: 1px solid #e6dece;
  padding-bottom: 14px;
}

:deep(.add-edge-dialog .el-dialog__body) {
  background-color: #f5f0e8;
}

:deep(.add-edge-dialog .el-dialog__footer) {
  border-top: 1px solid #e6dece;
  background-color: #f5f0e8;
}

:deep(.add-edge-dialog .el-select) {
  width: 100%;
}

:deep(.add-edge-dialog .el-input-number) {
  width: 100%;
}

:deep(.edit-grid-dialog) {
  border-radius: 14px;
  background-color: #f5f0e8;
}

:deep(.edit-grid-dialog .el-dialog__header) {
  border-bottom: 1px solid #e6dece;
  padding-bottom: 14px;
}

:deep(.edit-grid-dialog .el-dialog__body) {
  background-color: #f5f0e8;
}

:deep(.edit-grid-dialog .el-dialog__footer) {
  border-top: 1px solid #e6dece;
  background-color: #f5f0e8;
}

.edge-delete-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.edge-delete-chip {
  display: inline-flex;
  align-items: center;
  padding: 8px 14px;
  border-radius: 999px;
  border: 1px solid #dfd8cb;
  background: #f6f3ec;
  color: #3c3328;
  width: max-content;
  max-width: 100%;
}

.edge-delete-warning {
  border: 1px solid #ffc8c8;
  background: #fff3f3;
  border-radius: 12px;
  color: #d84949;
  padding: 12px 14px;
  line-height: 1.6;
  font-size: 14px;
}

.node-delete-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.node-delete-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-bottom: 6px;
}

.node-delete-icon {
  width: 40px;
  height: 40px;
  border-radius: 12px;
  border: 1px solid #ffcdcd;
  background: #fff4f4;
  color: #ef5353;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
}

.node-delete-title-wrap {
  display: flex;
  flex-direction: column;
  line-height: 1.15;
}

.node-delete-title-top {
  color: #ef5353;
  font-size: 15px;
  font-weight: 600;
}

.node-delete-title-main {
  color: #2f2923;
  font-size: 32px;
  font-weight: 600;
}

.node-delete-edge-list {
  margin-top: 4px;
  word-break: break-word;
}

.node-add-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.node-add-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-bottom: 6px;
}

.node-add-icon {
  width: 30px;
  height: 30px;
  border-radius: 12px;
  border: 1px solid #b6e9d7;
  background: #f0fbf6;
  color: #34b27f;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  font-weight: 700;
}

.node-add-title-wrap {
  display: flex;
  flex-direction: column;
  line-height: 1.15;
}

.node-add-title-top {
  color: #34b27f;
  font-size: 20px;
  font-weight: 600;
}

.node-add-title-main {
  color: #2f2923;
  font-size: 32px;
  font-weight: 600;
}

.edge-add-label {
  display: inline-block;
  margin-bottom: 5px;
}

.edge-add-option-label {
  display: inline-block;
  margin-right: 5px;
}

.node-add-required {
  color: #ef5353;
}

.node-add-hint {
  margin-top: -2px;
  font-size: 13px;
  color: #9a9183;
}

:deep(.compare-drawer .el-drawer__header) {
  margin-bottom: 0;
  padding: 16px 18px 12px;
  border-bottom: 1px solid #e6dece;
}

:deep(.compare-drawer .el-drawer__body) {
  padding: 12px 14px 16px;
  background: #fbfaf7;
}

.compare-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
  overflow-y: auto;
}

.compare-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 10px;
  padding: 8px;
  border: 1px solid #e5dfd0;
  border-radius: 12px;
  background: #fffdf8;
}

.compare-head-left {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1;
}

.compare-head-left label {
  color: #6d6255;
  font-size: 13px;
}

.compare-select {
  width: 100%;
}

.compare-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.compare-summary-card {
  border: 1px solid #e5dfd0;
  border-radius: 12px;
  background: #fffdf8;
  padding: 10px 12px;
  color: #5f5549;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.compare-summary-card.active {
  border-color: #b9d4ff;
  background: #f5f9ff;
}

.compare-section {
  border: 1px solid #e7e0d3;
  background: #fffdf8;
  border-radius: 12px;
  padding: 10px;
}

.compare-section h4 {
  margin: 0 0 8px;
  color: #4f463b;
  font-size: 14px;
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.metric-card {
  border-radius: 10px;
  border: 1px solid #d9d2c3;
  background: #f7f4ee;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.metric-title {
  font-size: 12px;
  color: #7e7467;
}

.metric-value {
  font-size: 15px;
  font-weight: 600;
}

.cmp-green {
  border-color: #bfe9d4;
  background: #f1fcf6;
  color: #1f9d64;
}

.cmp-red {
  border-color: #ffc8c8;
  background: #fff5f5;
  color: #d65050;
}

.cmp-blue {
  border-color: #bfd8ff;
  background: #f4f9ff;
  color: #2f7ddf;
}

.path-verdict {
  margin-top: 8px;
  font-size: 13px;
  color: #5f5549;
}

.centrality-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.centrality-row {
  display: flex;
  gap: 8px;
  justify-content: space-between;
  border-bottom: 1px dashed #e5dfd0;
  padding-bottom: 8px;
}

.centrality-meta {
  min-width: 130px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  color: #5a5044;
  font-size: 12px;
}

.centrality-bars {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.bar-line {
  display: grid;
  grid-template-columns: 18px 1fr 42px;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: #7a7063;
}

.bar-track {
  height: 6px;
  border-radius: 999px;
  background: #e3ddd1;
  overflow: hidden;
}

.bar-fill {
  height: 100%;
  border-radius: inherit;
}

.bar-fill.old {
  background: #b6afa2;
}

.bar-fill.new {
  background: #4d9cff;
}

.diff-tabs {
  margin-bottom: 8px;
}

.diff-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.diff-row {
  display: flex;
  align-items: center;
  gap: 8px;
  border: 1px solid #dcebdc;
  background: #f3fcf3;
  border-radius: 10px;
  padding: 8px 10px;
  color: #3d5b3d;
  font-size: 13px;
}

.diff-row.weight {
  border-color: #d8e6ff;
  background: #f4f8ff;
  color: #34558e;
  justify-content: space-between;
}

.diff-tag {
  border-radius: 999px;
  padding: 1px 8px;
  background: #d2f1d2;
  color: #2e6d2e;
  font-size: 12px;
}

.compare-empty {
  margin-top: 40px;
}

.chat-header {
  font-size: 30px;
  line-height: 1.15;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: #26221d;
}

.history-toggle-btn {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  border: 1px solid #ddd4c6;
  background: #faf6ef;
  color: #544b3f;
  font-size: 18px;
  padding: 0;
}

.chat-actions {
  padding: 0 20px 12px;
  display: flex;
  align-items: center;
  gap: 10px;
}

.chat-actions :deep(.el-button) {
  border-radius: 10px;
  border-color: #ddd4c6;
  color: #544b3f;
  background: #faf6ef;
}

.chat-actions :deep(.el-button--primary) {
  background: #2f2923;
  border-color: #2f2923;
  color: #f7f2e9;
}

.chat-actions :deep(.el-switch__core) {
  background: #ded6c8;
}

.chat-stream {
  flex: 1;
  overflow-y: auto;
  padding: 22px 24px 18px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.message-item {
  display: flex;
  flex-direction: column;
}

.message-item.user {
  align-items: flex-end;
}

.message-item.assistant {
  align-items: stretch;
}

.message-content {
  max-width: 100%;
  font-size: 14px;
  line-height: 1.72;
  min-width: 0;
}

.user-bubble-wrap {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}

.user-bubble {
  background-color: #ece7dd;
  color: #302a23;
  border-radius: 14px;
  padding: 10px 14px;
  max-width: min(96%, 1120px);
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: pre-wrap;
}

.assistant-bubble {
  background-color: transparent;
  color: #25211c;
  max-width: 100%;
  width: 100%;
}

.assistant-bubble.clickable {
  cursor: pointer;
}

.assistant-bubble.active .markdown-body {
  box-shadow: inset 3px 0 0 rgba(143, 123, 92, 0.32);
  padding-left: 12px;
}

.assistant-content {
  min-width: 0;
  max-width: min(100%, 1440px);
  width: 100%;
}

.markdown-body {
  background: transparent;
  padding: 0;
  border-radius: 0;
  border: none;
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: normal;
}

.snapshot-meta {
  display: inline-flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 8px;
  margin-top: 10px;
  font-size: 12px;
  color: #9a8f80;
  background: #f5f1e8;
  border-radius: 999px;
  padding: 6px 12px;
  width: max-content;
  max-width: 100%;
  white-space: nowrap;
}

.snapshot-meta span {
  white-space: nowrap;
}

.markdown-body :deep(p) {
  margin: 0 0 8px;
}

.markdown-body :deep(p:last-child) {
  margin-bottom: 0;
}

.markdown-body :deep(ul),
.markdown-body :deep(ol) {
  margin: 6px 0;
  padding-left: 20px;
}

.markdown-body :deep(blockquote) {
  margin: 8px 0;
  padding: 6px 10px;
  border-left: 3px solid #c4b49b;
  background: #efe9dd;
  color: #62584b;
  border-radius: 4px;
}

.markdown-body :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 8px 0;
}

.markdown-body :deep(th),
.markdown-body :deep(td) {
  border: 1px solid #e5e6eb;
  padding: 6px 8px;
  text-align: left;
}

.markdown-body :deep(th) {
  background: #ede7dc;
}

.markdown-body :deep(code):not(pre code) {
  background: #eae3d7;
  border-radius: 4px;
  padding: 2px 4px;
}

.markdown-body :deep(.code-block) {
  margin: 8px 0;
  border-radius: 8px;
  border: 1px solid #e5e6eb;
  overflow: hidden;
}

.markdown-body :deep(pre) {
  margin: 0;
  padding: 12px;
  background: #2f2a25;
  color: #f3eee5;
  overflow-x: auto;
}

.markdown-body :deep(pre code) {
  font-family: Consolas, "Courier New", monospace;
  font-size: 12px;
}

.markdown-body :deep(.copy-code-btn) {
  width: 100%;
  border: none;
  border-top: 1px solid #e5e6eb;
  background: #f8f4ec;
  font-size: 12px;
  padding: 6px 8px;
  color: #62584b;
  cursor: pointer;
}

.markdown-body :deep(.copy-code-btn:hover) {
  background: #efe9dd;
}

.chat-input-zone {
  padding: 8px 24px 18px;
}

.chat-input-wrapper {
  padding: 10px 10px 10px 16px;
  background: #fffdf8;
  border-radius: 999px;
  border: 1px solid #d8cfc2;
  box-shadow: 0 8px 20px rgba(67, 52, 31, 0.09);
  display: flex;
  align-items: center;
  gap: 8px;
  transition: all 0.3s ease;
}

.chat-input-wrapper:focus-within {
  border-color: #a18863;
  box-shadow:
    0 0 0 4px rgba(171, 145, 107, 0.16),
    0 10px 24px rgba(95, 74, 44, 0.14);
}

.chat-input-field :deep(.el-textarea__inner) {
  border: none !important;
  box-shadow: none !important;
  padding: 6px 0;
  background: transparent;
  max-height: 120px;
  font-size: 16px;
  color: #2c271f;
}

.send-btn {
  margin-bottom: 0;
  flex-shrink: 0;
  width: 40px;
  height: 40px;
  background: #2f2923;
  border-color: #2f2923;
  color: #f7f2e9;
  border-radius: 12px;
}

.input-hint {
  margin-top: 8px;
  text-align: right;
  font-size: 12px;
  color: #8e8577;
}

.engine-meta {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #d8cfbf;
  font-size: 12px;
  display: flex;
  align-items: center;
  gap: 8px;
}

.engine-tag {
  display: inline-block;
  padding: 2px 6px;
  border-radius: 4px;
  font-weight: bold;
  color: #fff;
}

.engine-meta.llm .engine-tag {
  background-color: #6f8b4a;
}

.engine-meta.rule .engine-tag {
  background-color: #a8783f;
}

.fallback-info {
  color: #857d70;
  display: flex;
  flex-direction: column;
}

.fallback-trigger {
  cursor: pointer;
  text-decoration: underline;
}

.fallback-detail {
  margin-top: 4px;
  padding: 4px;
  background: #eee8dc;
  border-radius: 4px;
  font-family: monospace;
  color: #25211c;
}

.llm-info {
  color: #8e8577;
  font-family: monospace;
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: #8e8577;
  gap: 16px;
}

.empty-title {
  font-size: 14px;
  font-weight: 500;
  color: #2b2721;
}

.quick-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
  padding: 0 16px;
}

.import-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.import-grid {
  display: grid;
  grid-template-columns: 72px 1fr;
  align-items: center;
  gap: 8px;
}

.import-grid label {
  font-size: 13px;
  color: #6f6658;
}

.import-switches {
  display: flex;
  gap: 14px;
  align-items: center;
}

.import-cols {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
}

.import-textarea {
  width: 100%;
  min-height: 180px;
  resize: vertical;
  border: 1px solid #ddd4c6;
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 13px;
  color: #2c271f;
  background: #fffdf8;
  outline: none;
}

.import-textarea:focus {
  border-color: #a18863;
  box-shadow: 0 0 0 3px rgba(171, 145, 107, 0.16);
}

.typing-indicator {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
}

.typing-indicator span {
  width: 4px;
  height: 4px;
  background: #c9cdd4;
  border-radius: 50%;
  animation: typing 1.4s infinite ease-in-out both;
}

.typing-indicator span:nth-child(1) {
  animation-delay: -0.32s;
}

.typing-indicator span:nth-child(2) {
  animation-delay: -0.16s;
}

@keyframes typing {
  0%,
  80%,
  100% {
    transform: scale(0);
  }
  40% {
    transform: scale(1);
  }
}
</style>
