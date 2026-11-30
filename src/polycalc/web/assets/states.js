// Estados padronizados de job, etapa e execução (design system, p. 5 e 10).
// Módulo puro (sem DOM): é o único lugar que traduz status do backend em rótulo e classe visual.

export const STATE_LABEL = {
  queued: "Na fila",
  preparing: "Preparando",
  running: "Executando",
  completed: "Concluído",
  warning: "Atenção",
  failed: "Falhou",
  cancelled: "Cancelado",
};

// "Pulada" não existe no PDF; é uma extensão declarada (AC-04-4: etapa pulada porque o pré-requisito falhou).
export const EXTRA_LABEL = { skipped: "Pulada" };

export const STATE_OF = {
  queued: "queued", pending: "queued", submitted: "queued",
  preparing: "preparing",
  running: "running", collecting: "running",
  completed: "completed", ready: "completed", ok: "completed",
  completed_with_warnings: "warning", ok_with_warnings: "warning",
  failed: "failed",
  cancelled: "cancelled",
  skipped: "skipped",
};

export function stateOf(status) {
  return STATE_OF[status] || null;
}

export function stateLabel(status) {
  const state = stateOf(status);
  if (!state) return String(status);
  return STATE_LABEL[state] || EXTRA_LABEL[state] || String(status);
}
