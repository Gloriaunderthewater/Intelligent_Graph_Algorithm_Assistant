<script setup>
import { Graph } from "@antv/g6";
import { onBeforeUnmount, onMounted, ref, watch } from "vue";

const props = defineProps({
  graphData: {
    type: Object,
    required: true,
  },
  replayVersion: {
    type: Number,
    default: 0,
  },
});
const emit = defineEmits([
  "graph-edit",
  "edge-delete-request",
  "node-edit-request",
  "edge-edit-request",
  "node-delete-request",
]);

const containerRef = ref(null);
let graphInstance = null;
let hasFittedView = false;
let previousNodeCount = 0;
let pendingEdgeSourceId = null;
let pendingEdgeSourcePosition = null;
let edgeCreating = false;
let nodeDragging = false;
let contextMenuActive = false;
let lastNodeClickId = null;
let lastNodeClickAt = 0;
const ASSIST_EDGE_ID = "__assist_edge__";
const ASSIST_NODE_ID = "__assist_node__";
const ANCHOR_PREFIX = "__anchor__";
let activeAnchorOwnerId = null;
let activeAnchorIds = [];
let hoverTargetNodeId = null;
const highlightCache = new Map();
const selectedEdgeKey = ref(null);
const runtimePositionCache = new Map();

const readFinitePosition = (item) => {
  const x = Number(item?.x ?? item?.style?.x);
  const y = Number(item?.y ?? item?.style?.y);
  if (!Number.isFinite(x) || !Number.isFinite(y)) {
    return null;
  }
  return { x, y };
};

const syncRuntimePositionCache = () => {
  if (!graphInstance?.getNodeData) {
    return;
  }
  const nodes = graphInstance.getNodeData() || [];
  if (!Array.isArray(nodes)) {
    return;
  }
  nodes.forEach((node) => {
    const id = String(node?.id ?? "");
    if (!id) {
      return;
    }
    const point = readFinitePosition(node);
    if (!point) {
      return;
    }
    runtimePositionCache.set(id, point);
  });
};

const cacheNodePositionFromEvent = (event, fallbackNodeId = null) => {
  const nodeId = fallbackNodeId || getEventNodeId(event);
  if (!nodeId) {
    return;
  }
  const point = readFinitePosition(
    event?.data || event?.target?.__data__ || event?.target || {},
  );
  if (!point) {
    return;
  }
  runtimePositionCache.set(String(nodeId), point);
};

const toGraphData = () => {
  const isDirectedGraph = !!props.graphData?.directed;
  const rawNodes = (props.graphData.nodes || []).map((node) => ({
    ...node,
    id: String(node.id),
  }));
  const edgeCount = (props.graphData.edges || []).length;
  const autoShowWeightLabel =
    edgeCount <= Math.max(24, Math.floor(rawNodes.length * 2.2));
  const nodes = rawNodes.map((node, index) => {
    const x = Number(node.x);
    const y = Number(node.y);
    if (Number.isFinite(x) && Number.isFinite(y)) {
      return {
        ...node,
        x,
        y,
        style: {
          ...(node.style || {}),
          x,
          y,
        },
      };
    }
    const cached = runtimePositionCache.get(String(node.id));
    if (cached) {
      return {
        ...node,
        x: cached.x,
        y: cached.y,
        style: {
          ...(node.style || {}),
          x: cached.x,
          y: cached.y,
        },
      };
    }
    const count = Math.max(1, rawNodes.length);
    const radius = Math.max(180, 32 * count);
    const angle = (Math.PI * 2 * index) / count;
    return {
      ...node,
      x: Math.cos(angle) * radius,
      y: Math.sin(angle) * radius,
      style: {
        ...(node.style || {}),
        x: Math.cos(angle) * radius,
        y: Math.sin(angle) * radius,
      },
    };
  });
  const edges = (props.graphData.edges || []).map((edge, index) => {
    const edgeKey = buildEdgeKey(edge, index);
    const selected = selectedEdgeKey.value === edgeKey;
    return {
      ...edge,
      source: String(edge.source),
      target: String(edge.target),
      __edgeKey: edgeKey,
      style: {
        ...(edge.style || {}),
        stroke: selected ? "#722ed1" : edge?.style?.stroke || "#91caff",
        lineWidth: selected
          ? Math.max(3, Number(edge?.style?.lineWidth || 1) + 1)
          : edge?.style?.lineWidth || 1,
        endArrow:
          edge?.style?.endArrow != null ? edge.style.endArrow : isDirectedGraph,
        showWeightLabel:
          edge?.style?.showWeightLabel != null
            ? edge.style.showWeightLabel
            : autoShowWeightLabel,
      },
    };
  });
  return { nodes, edges };
};

const cloneGraphData = (data) => ({
  nodes: (data?.nodes || []).map((node) => ({
    id: String(node.id),
    label: node.label != null ? String(node.label) : undefined,
    size: Number.isFinite(Number(node.size)) ? Number(node.size) : undefined,
    x: Number.isFinite(Number(node.x)) ? Number(node.x) : undefined,
    y: Number.isFinite(Number(node.y)) ? Number(node.y) : undefined,
    style: { ...(node.style || {}) },
  })),
  edges: (data?.edges || []).map((edge) => ({
    source: String(edge.source),
    target: String(edge.target),
    weight: Number.isFinite(Number(edge.weight))
      ? Number(edge.weight)
      : undefined,
    style: { ...(edge.style || {}) },
    distance:
      edge.distance != null && Number.isFinite(Number(edge.distance))
        ? Number(edge.distance)
        : undefined,
    time:
      edge.time != null && Number.isFinite(Number(edge.time))
        ? Number(edge.time)
        : undefined,
    cost:
      edge.cost != null && Number.isFinite(Number(edge.cost))
        ? Number(edge.cost)
        : undefined,
  })),
  directed: !!data?.directed,
});

const emitGraphEdit = (beforeState, afterState, description) => {
  emit("graph-edit", {
    before: cloneGraphData(beforeState),
    after: cloneGraphData(afterState),
    description,
  });
};

const buildEdgeKey = (edge, index) =>
  `${String(edge.source)}__${String(edge.target)}__${index}`;

const findEdgeIndexByKey = (key, data) => {
  const edges = data?.edges || [];
  return edges.findIndex((edge, index) => buildEdgeKey(edge, index) === key);
};

const getEventNodeId = (event) => {
  const nodes = props.graphData?.nodes || [];
  const targetId = event?.target?.id != null ? String(event.target.id) : "";
  if (targetId && nodes.some((node) => String(node.id) === targetId)) {
    return targetId;
  }
  const datum =
    event?.data ||
    event?.target?.__data__ ||
    (targetId && graphInstance?.getElementData
      ? graphInstance.getElementData(targetId)
      : null);
  if (datum?.id != null) {
    const candidateId = String(datum.id);
    if (nodes.some((node) => String(node.id) === candidateId)) {
      return candidateId;
    }
  }
  if (targetId) {
    const fuzzy = nodes.find((node) => targetId.includes(String(node.id)));
    if (fuzzy) {
      return String(fuzzy.id);
    }
  }
  return null;
};

const getEventRawNodeId = (event) => {
  const targetId = event?.target?.id;
  if (targetId != null && targetId !== "") {
    return String(targetId);
  }
  const datum =
    event?.data ||
    event?.target?.__data__ ||
    (targetId && graphInstance?.getElementData
      ? graphInstance.getElementData(targetId)
      : null);
  if (datum?.id != null) {
    return String(datum.id);
  }
  return null;
};

const getEventEdgeKey = (event) => {
  const meta = getEventEdgeMeta(event);
  return meta?.edgeKey || null;
};

const getEventEdgeMeta = (event) => {
  const targetId = event?.target?.id;
  const datum =
    event?.data ||
    event?.target?.__data__ ||
    (targetId && graphInstance?.getElementData
      ? graphInstance.getElementData(targetId)
      : null);
  if (!datum) {
    return null;
  }
  const source = String(datum.source ?? "");
  const target = String(datum.target ?? "");
  const targetData = props.graphData;
  const matchedIndex = (targetData?.edges || []).findIndex(
    (edge, index) =>
      buildEdgeKey(edge, index) === datum.__edgeKey ||
      (String(edge.source) === source &&
        String(edge.target) === target &&
        (!targetData.directed ||
          String(edge.source) === source ||
          String(edge.target) === target)),
  );
  if (matchedIndex < 0) {
    return null;
  }
  const matchedEdge = targetData.edges[matchedIndex];
  const style = matchedEdge.style || {};
  const distance = Number(
    matchedEdge.distance ??
      style.distance ??
      matchedEdge.weight ??
      style.weight,
  );
  const time = Number(matchedEdge.time ?? style.time);
  const cost = Number(matchedEdge.cost ?? style.cost);
  const toll = Number(matchedEdge.toll ?? style.toll);
  return {
    edgeKey: buildEdgeKey(matchedEdge, matchedIndex),
    edgeIndex: matchedIndex,
    source: String(matchedEdge.source),
    target: String(matchedEdge.target),
    distance: Number.isFinite(distance) ? distance : 1,
    time: Number.isFinite(time) ? time : 1,
    cost: Number.isFinite(cost) ? cost : 1,
    toll: Number.isFinite(toll) ? toll : 0,
  };
};

const getNodeDisplayLabel = (nodeId) => {
  const matched = (props.graphData?.nodes || []).find(
    (node) => String(node.id) === String(nodeId),
  );
  return matched?.label || String(nodeId);
};

const getAffectedEdgesForNode = (nodeId) => {
  const id = String(nodeId);
  const edges = props.graphData?.edges || [];
  return edges
    .filter((edge) => String(edge.source) === id || String(edge.target) === id)
    .map((edge, index) => ({
      edgeIndex: index,
      source: String(edge.source),
      target: String(edge.target),
      sourceLabel: getNodeDisplayLabel(edge.source),
      targetLabel: getNodeDisplayLabel(edge.target),
    }));
};

const emitNodeEditRequest = (nodeId) => {
  if (!nodeId) {
    return;
  }
  const node = (props.graphData?.nodes || []).find(
    (item) => String(item.id) === String(nodeId),
  );
  if (!node) {
    return;
  }
  emit("node-edit-request", {
    nodeId: String(node.id),
    nodeLabel: node.label || String(node.id),
  });
};

const generateNodeId = (data) => {
  const used = new Set((data?.nodes || []).map((node) => String(node.id)));
  let seq = (data?.nodes || []).length + 1;
  while (used.has(`N${seq}`)) {
    seq += 1;
  }
  return `N${seq}`;
};

const deleteSelectedEdge = () => {
  if (!selectedEdgeKey.value) {
    return;
  }
  const before = cloneGraphData(props.graphData);
  const edgeIndex = findEdgeIndexByKey(selectedEdgeKey.value, before);
  if (edgeIndex < 0) {
    return;
  }
  before.edges.splice(edgeIndex, 1);
  selectedEdgeKey.value = null;
  emitGraphEdit(props.graphData, before, "delete edge");
};

const deleteNodeById = (nodeId) => {
  if (!nodeId) {
    return;
  }
  const before = cloneGraphData(props.graphData);
  const exists = before.nodes.some(
    (node) => String(node.id) === String(nodeId),
  );
  if (!exists) {
    return;
  }
  const next = cloneGraphData(before);
  next.nodes = next.nodes.filter((node) => String(node.id) !== String(nodeId));
  next.edges = next.edges.filter(
    (edge) =>
      String(edge.source) !== String(nodeId) &&
      String(edge.target) !== String(nodeId),
  );
  selectedEdgeKey.value = null;
  emitGraphEdit(before, next, "delete node");
};

const setDragBehaviorEnabled = (enabled) => {
  if (!graphInstance?.updateBehavior) {
    return;
  }
  try {
    graphInstance.updateBehavior({
      key: "drag-element-main",
      enable: enabled,
    });
  } catch {}
};

const getGraphBehaviors = () => [
  "drag-canvas",
  "zoom-canvas",
  {
    type: "drag-element",
    key: "drag-element-main",
    enable: (event) => {
      return ["node", "combo"].includes(event?.targetType);
    },
  },
  "hover-activate",
];

const forceResetDragBehavior = () => {
  if (!graphInstance?.setBehaviors) {
    return;
  }
  try {
    graphInstance.setBehaviors(getGraphBehaviors());
  } catch {}
};

const persistNodePosition = (nodeId) => {
  if (!nodeId || !graphInstance?.getNodeData) {
    return;
  }
  const cachedPoint = runtimePositionCache.get(String(nodeId));
  const runtimeNode = graphInstance.getNodeData(nodeId);
  const x = Number(cachedPoint?.x ?? runtimeNode?.x ?? runtimeNode?.style?.x);
  const y = Number(cachedPoint?.y ?? runtimeNode?.y ?? runtimeNode?.style?.y);
  if (!Number.isFinite(x) || !Number.isFinite(y)) {
    return;
  }
  runtimePositionCache.set(String(nodeId), { x, y });
  const before = cloneGraphData(props.graphData);
  const next = cloneGraphData(props.graphData);
  const target = next.nodes.find((node) => String(node.id) === String(nodeId));
  if (!target) {
    return;
  }
  const prevX = Number(target.x);
  const prevY = Number(target.y);
  if (Number.isFinite(prevX) && Number.isFinite(prevY)) {
    if (Math.abs(prevX - x) < 0.01 && Math.abs(prevY - y) < 0.01) {
      return;
    }
  }
  target.x = x;
  target.y = y;
  target.style = { ...(target.style || {}), x, y };
  emitGraphEdit(before, next, "move node");
};

const persistRuntimeNodePositions = () => {
  if (!graphInstance?.getNodeData) {
    return;
  }
  const runtimeNodes = graphInstance.getNodeData() || [];
  if (runtimeNodes.length === 0) {
    return;
  }
  const before = cloneGraphData(props.graphData);
  const next = cloneGraphData(props.graphData);
  const positionMap = new Map();
  runtimeNodes.forEach((node) => {
    const id = String(node?.id ?? "");
    const x = Number(node?.x ?? node?.style?.x);
    const y = Number(node?.y ?? node?.style?.y);
    if (!id || !Number.isFinite(x) || !Number.isFinite(y)) {
      return;
    }
    positionMap.set(id, { x, y });
  });
  let changed = false;
  next.nodes = next.nodes.map((node) => {
    const runtime =
      positionMap.get(String(node.id)) ||
      runtimePositionCache.get(String(node.id));
    if (!runtime) {
      return node;
    }
    const prevX = Number(node?.x);
    const prevY = Number(node?.y);
    if (
      Number.isFinite(prevX) &&
      Number.isFinite(prevY) &&
      Math.abs(prevX - runtime.x) < 0.01 &&
      Math.abs(prevY - runtime.y) < 0.01
    ) {
      return node;
    }
    changed = true;
    return {
      ...node,
      x: runtime.x,
      y: runtime.y,
      style: {
        ...(node.style || {}),
        x: runtime.x,
        y: runtime.y,
      },
    };
  });
  if (changed) {
    emitGraphEdit(before, next, "move node");
  }
};

const getCanvasPoint = (event) => {
  const x = Number.isFinite(Number(event?.canvas?.x))
    ? Number(event.canvas.x)
    : Number.isFinite(Number(event?.x))
      ? Number(event.x)
      : null;
  const y = Number.isFinite(Number(event?.canvas?.y))
    ? Number(event.canvas.y)
    : Number.isFinite(Number(event?.y))
      ? Number(event.y)
      : null;
  if (x == null || y == null) {
    return null;
  }
  return { x, y };
};

const isAnchorNodeId = (nodeId) =>
  typeof nodeId === "string" && nodeId.startsWith(ANCHOR_PREFIX);

const parseAnchorNodeOwnerId = (anchorId) => {
  if (!isAnchorNodeId(anchorId)) {
    return null;
  }
  const segments = anchorId.split("__");
  return segments.length >= 3 ? segments[2] : null;
};

const getNodeRadius = (nodeData) =>
  Math.max(12, Number(nodeData?.size ?? nodeData?.style?.size ?? 24) / 2);

const buildAnchorNodes = (nodeId) => {
  if (!graphInstance?.getNodeData || !nodeId) {
    return [];
  }
  const nodeData = graphInstance.getNodeData(nodeId);
  if (!nodeData) {
    return [];
  }
  const centerX = Number(nodeData?.x ?? nodeData?.style?.x);
  const centerY = Number(nodeData?.y ?? nodeData?.style?.y);
  if (!Number.isFinite(centerX) || !Number.isFinite(centerY)) {
    return [];
  }
  const radius = getNodeRadius(nodeData) + 2;
  const points = [
    { key: "top", x: centerX, y: centerY - radius },
    { key: "right", x: centerX + radius, y: centerY },
    { key: "bottom", x: centerX, y: centerY + radius },
    { key: "left", x: centerX - radius, y: centerY },
  ];
  return points.map((point) => ({
    id: `${ANCHOR_PREFIX}${nodeId}__${point.key}`,
    style: {
      x: point.x,
      y: point.y,
      size: 8,
      fill: "#ffffff",
      stroke: "#1677ff",
      lineWidth: 2,
      cursor: "crosshair",
      shadowColor: "rgba(22,119,255,0.35)",
      shadowBlur: 6,
    },
  }));
};

const clearAnchorNodes = async () => {
  if (!graphInstance || activeAnchorIds.length === 0) {
    activeAnchorOwnerId = null;
    activeAnchorIds = [];
    return;
  }
  let idsToRemove = [...activeAnchorIds];
  try {
    const allNodes = graphInstance.getNodeData() || [];
    const prefixed = allNodes
      .map((node) => String(node?.id ?? ""))
      .filter((id) => isAnchorNodeId(id));
    if (prefixed.length > 0) {
      idsToRemove = Array.from(new Set([...idsToRemove, ...prefixed]));
    }
  } catch {}
  try {
    if (idsToRemove.length > 0) {
      graphInstance.removeNodeData(idsToRemove);
    }
    await graphInstance.draw();
  } catch {}
  activeAnchorOwnerId = null;
  activeAnchorIds = [];
  if (containerRef.value) {
    containerRef.value.style.cursor = "";
  }
};

const showAnchorNodes = async (nodeId) => {
  if (!graphInstance || edgeCreating) {
    return;
  }
  if (!nodeId || isAnchorNodeId(nodeId)) {
    return;
  }
  if (activeAnchorOwnerId === nodeId && activeAnchorIds.length > 0) {
    return;
  }
  await clearAnchorNodes();
  const anchors = buildAnchorNodes(nodeId);
  if (anchors.length === 0) {
    return;
  }
  graphInstance.addNodeData(anchors);
  await graphInstance.draw();
  activeAnchorOwnerId = nodeId;
  activeAnchorIds = anchors.map((item) => item.id);
};

const getAnchorPointForNode = (nodeId, referencePoint) => {
  if (!graphInstance?.getNodeData) {
    return null;
  }
  const nodeData = graphInstance.getNodeData(nodeId);
  if (!nodeData) {
    return null;
  }
  const centerX = Number(nodeData?.x ?? nodeData?.style?.x);
  const centerY = Number(nodeData?.y ?? nodeData?.style?.y);
  if (!Number.isFinite(centerX) || !Number.isFinite(centerY)) {
    return null;
  }
  const radius = getNodeRadius(nodeData) + 2;
  const anchors = [
    { x: centerX, y: centerY - radius },
    { x: centerX + radius, y: centerY },
    { x: centerX, y: centerY + radius },
    { x: centerX - radius, y: centerY },
  ];
  if (!referencePoint) {
    return anchors[0];
  }
  let nearest = anchors[0];
  let nearestDist = Number.POSITIVE_INFINITY;
  anchors.forEach((anchor) => {
    const dx = anchor.x - referencePoint.x;
    const dy = anchor.y - referencePoint.y;
    const dist = dx * dx + dy * dy;
    if (dist < nearestDist) {
      nearest = anchor;
      nearestDist = dist;
    }
  });
  return nearest;
};

const setTargetHighlight = async (nodeId) => {
  if (!graphInstance) {
    return;
  }
  if (hoverTargetNodeId && hoverTargetNodeId !== nodeId) {
    const cached = highlightCache.get(hoverTargetNodeId);
    if (cached) {
      graphInstance.updateNodeData([{ id: hoverTargetNodeId, style: cached }]);
      highlightCache.delete(hoverTargetNodeId);
      await graphInstance.draw();
    }
    hoverTargetNodeId = null;
  }
  if (!nodeId || nodeId === hoverTargetNodeId) {
    return;
  }
  const nodeData = graphInstance.getNodeData(nodeId);
  if (!nodeData) {
    return;
  }
  const originalStyle = { ...(nodeData.style || {}) };
  highlightCache.set(nodeId, originalStyle);
  graphInstance.updateNodeData([
    {
      id: nodeId,
      style: {
        ...originalStyle,
        stroke: "#fa8c16",
        lineWidth: Math.max(2, Number(originalStyle.lineWidth || 1) + 1),
        shadowColor: "rgba(250,140,22,0.45)",
        shadowBlur: 10,
      },
    },
  ]);
  hoverTargetNodeId = nodeId;
  await graphInstance.draw();
};

const clearAssistEdge = async () => {
  if (!graphInstance) {
    return;
  }
  let changed = false;
  try {
    if (graphInstance.getNodeData(ASSIST_NODE_ID)) {
      graphInstance.removeNodeData([ASSIST_NODE_ID]);
      changed = true;
    }
  } catch {}
  try {
    if (graphInstance.getEdgeData(ASSIST_EDGE_ID)) {
      graphInstance.removeEdgeData([ASSIST_EDGE_ID]);
      changed = true;
    }
  } catch {}
  if (changed) {
    try {
      await graphInstance.draw();
    } catch {}
  }
  await setTargetHighlight(null);
};

const startAssistEdge = async (sourceNodeId, point) => {
  if (!graphInstance || !sourceNodeId || !point) {
    return;
  }
  await clearAssistEdge();
  const startPoint = getAnchorPointForNode(sourceNodeId, point) || point;
  graphInstance.addNodeData([
    {
      id: ASSIST_NODE_ID,
      style: {
        x: point.x,
        y: point.y,
        size: 1,
        visibility: "hidden",
      },
    },
  ]);
  graphInstance.addEdgeData([
    {
      id: ASSIST_EDGE_ID,
      source: ASSIST_NODE_ID,
      target: ASSIST_NODE_ID,
      style: {
        stroke: "#1677ff",
        lineDash: [6, 4],
        lineWidth: 2,
        pointerEvents: "none",
        x1: startPoint.x,
        y1: startPoint.y,
        x2: point.x,
        y2: point.y,
      },
    },
  ]);
  graphInstance.updateEdgeData([
    {
      id: ASSIST_EDGE_ID,
      source: sourceNodeId,
      target: ASSIST_NODE_ID,
      style: {
        stroke: "#1677ff",
        lineDash: [6, 4],
        lineWidth: 2,
        pointerEvents: "none",
      },
    },
  ]);
  await graphInstance.draw();
};

const updateAssistEdge = async (point) => {
  if (!graphInstance || !edgeCreating || !point) {
    return;
  }
  try {
    graphInstance.updateNodeData([
      {
        id: ASSIST_NODE_ID,
        style: {
          x: point.x,
          y: point.y,
        },
      },
    ]);
    await graphInstance.draw();
  } catch {}
};

const shouldStartEdgeCreate = (nodeId, event) => {
  if (!graphInstance || !nodeId) {
    return false;
  }
  const point = getCanvasPoint(event);
  if (!point) {
    return false;
  }
  const bounds = event?.target?.getBounds?.();
  if (bounds) {
    const minX = Number(bounds.min?.[0]);
    const minY = Number(bounds.min?.[1]);
    const maxX = Number(bounds.max?.[0]);
    const maxY = Number(bounds.max?.[1]);
    if (
      Number.isFinite(minX) &&
      Number.isFinite(minY) &&
      Number.isFinite(maxX) &&
      Number.isFinite(maxY)
    ) {
      const distToEdge = Math.min(
        Math.abs(point.x - minX),
        Math.abs(maxX - point.x),
        Math.abs(point.y - minY),
        Math.abs(maxY - point.y),
      );
      return distToEdge <= 10;
    }
  }
  const nodeData = graphInstance.getNodeData(nodeId);
  const centerX = Number(nodeData?.x);
  const centerY = Number(nodeData?.y);
  const size = Number(nodeData?.size ?? nodeData?.style?.size ?? 24);
  if (!Number.isFinite(centerX) || !Number.isFinite(centerY)) {
    return true;
  }
  const radius = Math.max(8, size / 2);
  const dx = point.x - centerX;
  const dy = point.y - centerY;
  const dist = Math.sqrt(dx * dx + dy * dy);
  return dist >= radius * 0.62;
};

const resolvePointerTargetNodeId = (event, sourceNodeId) => {
  if (event?.targetType === "node") {
    const directId = getEventNodeId(event);
    if (directId && directId !== sourceNodeId) {
      return directId;
    }
  }
  const point = getCanvasPoint(event);
  if (!point || !graphInstance?.getNodeData) {
    return null;
  }
  const nodes = graphInstance.getNodeData() || [];
  let bestNodeId = null;
  let bestDist = Number.POSITIVE_INFINITY;
  nodes.forEach((node) => {
    const nodeId = String(node?.id ?? "");
    if (
      !nodeId ||
      nodeId === sourceNodeId ||
      nodeId === ASSIST_NODE_ID ||
      isAnchorNodeId(nodeId)
    ) {
      return;
    }
    const x = Number(node?.x ?? node?.style?.x);
    const y = Number(node?.y ?? node?.style?.y);
    const size = Number(node?.size ?? node?.style?.size ?? 24);
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      return;
    }
    const dx = point.x - x;
    const dy = point.y - y;
    const dist = Math.sqrt(dx * dx + dy * dy);
    const threshold = Math.max(14, size * 0.75);
    if (dist <= threshold && dist < bestDist) {
      bestDist = dist;
      bestNodeId = nodeId;
    }
  });
  return bestNodeId;
};

const createEdgeBetweenNodes = (sourceNodeId, targetNodeId) => {
  if (!sourceNodeId || !targetNodeId || sourceNodeId === targetNodeId) {
    return false;
  }
  const before = cloneGraphData(props.graphData);
  const next = cloneGraphData(props.graphData);
  const exists = next.edges.some(
    (edge) =>
      (String(edge.source) === sourceNodeId &&
        String(edge.target) === targetNodeId) ||
      (!next.directed &&
        String(edge.source) === targetNodeId &&
        String(edge.target) === sourceNodeId),
  );
  if (exists) {
    return false;
  }
  next.edges.push({
    source: sourceNodeId,
    target: targetNodeId,
    weight: 1,
    style: {
      distance: 1,
      time: 1,
      cost: 1,
      toll: false,
      endArrow: !!props.graphData?.directed,
    },
  });
  const sourceNode = next.nodes.find(
    (node) => String(node.id) === sourceNodeId,
  );
  if (
    sourceNode &&
    pendingEdgeSourcePosition &&
    Number.isFinite(Number(pendingEdgeSourcePosition.x)) &&
    Number.isFinite(Number(pendingEdgeSourcePosition.y))
  ) {
    sourceNode.x = Number(pendingEdgeSourcePosition.x);
    sourceNode.y = Number(pendingEdgeSourcePosition.y);
    sourceNode.style = {
      ...(sourceNode.style || {}),
      x: sourceNode.x,
      y: sourceNode.y,
    };
  }
  emitGraphEdit(before, next, "create edge");
  return true;
};

const bindEditableInteractions = () => {
  if (!graphInstance) {
    return;
  }
  graphInstance.on("node:dblclick", (event) => {
    if (contextMenuActive || nodeDragging) {
      return;
    }
    const nodeId = getEventNodeId(event);
    emitNodeEditRequest(nodeId);
    lastNodeClickId = null;
    lastNodeClickAt = 0;
  });
  graphInstance.on("node:click", (event) => {
    if (contextMenuActive || nodeDragging) {
      return;
    }
    const nodeId = getEventNodeId(event);
    if (!nodeId) {
      return;
    }
    const now = Date.now();
    if (lastNodeClickId === String(nodeId) && now - lastNodeClickAt <= 320) {
      emitNodeEditRequest(nodeId);
      lastNodeClickId = null;
      lastNodeClickAt = 0;
      return;
    }
    lastNodeClickId = String(nodeId);
    lastNodeClickAt = now;
  });
  graphInstance.on("node:contextmenu", (event) => {
    event?.preventDefault?.();
    event?.stopPropagation?.();
    event?.originalEvent?.preventDefault?.();
    pendingEdgeSourceId = null;
    pendingEdgeSourcePosition = null;
    edgeCreating = false;
    nodeDragging = false;
    contextMenuActive = true;
    clearAssistEdge();
    const nodeId = getEventNodeId(event);
    if (!nodeId) {
      contextMenuActive = false;
      return;
    }
    contextMenuActive = false;
    emit("node-delete-request", {
      nodeId: String(nodeId),
      nodeLabel: getNodeDisplayLabel(nodeId),
      affectedEdges: getAffectedEdgesForNode(nodeId),
    });
  });
  graphInstance.on("node:dragend", (event) => {
    if (contextMenuActive) {
      nodeDragging = false;
      return;
    }
    nodeDragging = false;
    const nodeId = getEventNodeId(event);
    cacheNodePositionFromEvent(event, nodeId);
    if (nodeId) {
      persistNodePosition(nodeId);
      return;
    }
    persistRuntimeNodePositions();
  });
  graphInstance.on("node:drag", (event) => {
    if (contextMenuActive) {
      return;
    }
    cacheNodePositionFromEvent(event);
  });
  graphInstance.on("node:dragstart", (event) => {
    const originalEvent = event?.originalEvent || event;
    const button = Number(originalEvent?.button);
    if (Number.isFinite(button) && button !== 0) {
      nodeDragging = false;
      return;
    }
    if (contextMenuActive) {
      nodeDragging = false;
      return;
    }
    nodeDragging = true;
    pendingEdgeSourceId = null;
    pendingEdgeSourcePosition = null;
    if (edgeCreating) {
      edgeCreating = false;
      clearAssistEdge();
    }
  });
  graphInstance.on("edge:click", (event) => {
    selectedEdgeKey.value = getEventEdgeKey(event);
    updateGraphData();
  });
  graphInstance.on("edge:dblclick", (event) => {
    const meta = getEventEdgeMeta(event);
    if (!meta) {
      return;
    }
    selectedEdgeKey.value = meta.edgeKey;
    emit("edge-edit-request", {
      ...meta,
      sourceLabel: getNodeDisplayLabel(meta.source),
      targetLabel: getNodeDisplayLabel(meta.target),
    });
  });
  graphInstance.on("edge:contextmenu", (event) => {
    event?.preventDefault?.();
    event?.stopPropagation?.();
    const meta = getEventEdgeMeta(event);
    if (!meta) {
      return;
    }
    selectedEdgeKey.value = meta.edgeKey;
    emit("edge-delete-request", {
      ...meta,
      sourceLabel: getNodeDisplayLabel(meta.source),
      targetLabel: getNodeDisplayLabel(meta.target),
    });
  });
  graphInstance.on("canvas:click", () => {
    if (selectedEdgeKey.value) {
      selectedEdgeKey.value = null;
      updateGraphData();
    }
  });
};

const createGraph = () => {
  if (!containerRef.value) {
    return;
  }
  const width = containerRef.value.clientWidth || 800;
  const height = containerRef.value.clientHeight || 600;
  graphInstance = new Graph({
    container: containerRef.value,
    width,
    height,
    data: toGraphData(),
    node: {
      style: {
        labelText: (d) =>
          isAnchorNodeId(String(d.id)) || String(d.id) === ASSIST_NODE_ID
            ? ""
            : d.label || d.id,
        size: (d) => d.size || 24,
        fill: (d) => d.style?.fill || "#69c0ff",
        stroke: "#1677ff",
        lineWidth: 1,
      },
    },
    edge: {
      style: {
        stroke: (d) => d.style?.stroke || "#91caff",
        lineWidth: (d) => d.style?.lineWidth || 1,
        labelText: (d) => (d?.style?.showWeightLabel ? formatEdgeLabel(d) : ""),
        labelFill: "#5f564a",
        labelFontSize: 11,
        labelBackground: true,
        labelBackgroundFill: "rgba(252, 251, 247, 0.9)",
        labelBackgroundRadius: 4,
        labelPadding: [2, 4],
        labelOffsetY: -4,
        endArrow: (d) =>
          d.style?.endArrow
            ? {
                path: "M 0,0 L 8,4 L 8,-4 Z",
                fill: d.style?.stroke || "#91caff",
              }
            : undefined,
      },
    },
    behaviors: getGraphBehaviors(),
  });
  graphInstance.render();
  bindEditableInteractions();
  const currentNodeCount = (props.graphData.nodes || []).length;
  previousNodeCount = currentNodeCount;
  if (
    currentNodeCount > 0 &&
    !hasFittedView &&
    typeof graphInstance.fitView === "function"
  ) {
    graphInstance.fitView();
    hasFittedView = true;
  }
  syncRuntimePositionCache();
};

const updateGraphData = (forceFit = false) => {
  if (!graphInstance) {
    return;
  }
  const currentNodeCount = (props.graphData.nodes || []).length;
  const data = toGraphData();
  if (typeof graphInstance.setData === "function") {
    graphInstance.setData(data);
    graphInstance.render();
    syncRuntimePositionCache();
    if (currentNodeCount === 0) {
      hasFittedView = false;
      runtimePositionCache.clear();
    } else if (
      (forceFit || previousNodeCount === 0 || !hasFittedView) &&
      typeof graphInstance.fitView === "function"
    ) {
      graphInstance.fitView();
      hasFittedView = true;
    }
    previousNodeCount = currentNodeCount;
    return;
  }
  graphInstance.destroy();
  graphInstance = null;
  if (currentNodeCount === 0) {
    hasFittedView = false;
    previousNodeCount = 0;
  }
  createGraph();
};

const resizeGraph = () => {
  if (!graphInstance || !containerRef.value) {
    return;
  }
  const width = containerRef.value.clientWidth || 800;
  const height = containerRef.value.clientHeight || 600;
  if (typeof graphInstance.resize === "function") {
    graphInstance.resize(width, height);
  }
};

const formatEdgeLabel = (edge) => {
  const distance = Number(edge?.distance ?? edge?.style?.distance);
  const time = Number(edge?.time ?? edge?.style?.time);
  const cost = Number(edge?.cost ?? edge?.style?.cost);
  if (
    Number.isFinite(distance) &&
    distance > 0 &&
    Number.isFinite(time) &&
    time > 0 &&
    Number.isFinite(cost) &&
    cost > 0
  ) {
    return `d=${distance.toFixed(1)} t=${time.toFixed(1)} c=${cost.toFixed(1)}`;
  }
  const weight = Number(edge?.weight ?? edge?.style?.weight);
  if (Number.isFinite(weight) && weight > 0) {
    return `w=${weight.toFixed(2)}`;
  }
  return edge?.label || "";
};

onMounted(() => {
  createGraph();
  window.addEventListener("resize", resizeGraph);
  window.addEventListener("keydown", handleKeyboardDelete);
});

watch(
  () => [props.graphData?.nodes, props.graphData?.edges],
  () => {
    updateGraphData();
  },
);

watch(
  () => props.replayVersion,
  () => {
    updateGraphData(true);
  },
);

onBeforeUnmount(() => {
  window.removeEventListener("resize", resizeGraph);
  window.removeEventListener("keydown", handleKeyboardDelete);
  if (graphInstance) {
    graphInstance.destroy();
    graphInstance = null;
  }
});

const handleKeyboardDelete = (event) => {
  if (event.key === "Escape") {
    if (edgeCreating) {
      event.preventDefault();
      pendingEdgeSourceId = null;
      pendingEdgeSourcePosition = null;
      edgeCreating = false;
      clearAssistEdge();
      clearAnchorNodes();
    }
    return;
  }
  if (event.key !== "Delete" && event.key !== "Backspace") {
    return;
  }
  const activeElement = document.activeElement;
  if (
    activeElement &&
    (activeElement.tagName === "INPUT" ||
      activeElement.tagName === "TEXTAREA" ||
      activeElement.isContentEditable)
  ) {
    return;
  }
  if (!selectedEdgeKey.value) {
    return;
  }
  event.preventDefault();
  deleteSelectedEdge();
};
</script>

<template>
  <div ref="containerRef" class="graph-canvas"></div>
</template>

<style scoped>
.graph-canvas {
  width: 100%;
  height: 100%;
  background: transparent;
}
</style>
