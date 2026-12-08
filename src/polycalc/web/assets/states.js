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

// ---------------------------------------------------------------------------
// Estado do envio ao computador de cálculo (R6). Um lugar só para a janela da execução, a Visão geral e Resultados.
// ---------------------------------------------------------------------------

// Envio cujo início ficou sem resposta (fila ou conferência): o cálculo pode estar rodando. Censor (#51 r2, #53 r1): só
// as mensagens de service._launch que começam por "Não consegui confirmar o início" contam; um sbatch recusado depois
// da cópia é falha comum. Versões anteriores gravavam a exceção crua (TimeoutExpired): também conta.
export const UNCONFIRMED_START = "Não consegui confirmar o início";
export const sendUnconfirmed = (r) => r.mode === "remote" && r.status === "failed" && !r.remote_job_id
  && (r.errors || []).some((e) => String(e).startsWith(UNCONFIRMED_START) || /^TimeoutExpired\b/.test(e));
// Envio que falhou antes de virar job e não está "não confirmado": o pacote não foi copiado, a fila recusou o job ou a
// máquina respondeu que ele não começou. Venustas (#51 r3, #53 r1): um estado só, "não começou", com o caminho para
// calcular de novo (antes a recusa da fila ficava sem estado, com "0 de 1 prontos" e "Na fila").
export const sendNotSent = (r) => r.mode === "remote" && r.status === "failed" && !r.remote_job_id && !sendUnconfirmed(r);
const REMOTE_LIVE = ["submitted", "running", "collecting"];

// R7 (M1, M3): um estado só do envio ao computador de cálculo, igual na janela, na lista de Execuções, nas tarefas e
// nas abas do estudo. Sem fila (follow diferente de "queue", #57) o run.sh roda direto: "Na fila" não existia; a coleta
// é "Trazendo resultados" (antes também aparecia "Na fila"). null quando o envio não está no computador de cálculo.
// "Na fila" vem do perfil (follow "queue"), não de auto_follow: um envio sem fila que o vigia parou não está na fila.
export function sendStatusLabel(p) {
  if (!p || p.mode !== "remote" || !p.remote_job_id || !REMOTE_LIVE.includes(p.status)) return null;
  if (p.status === "collecting") return "Trazendo resultados";
  if (p.status === "running") return "Calculando no computador de cálculo";
  return p.follow === "queue" ? "Na fila do computador de cálculo" : "No computador de cálculo";
}
// Envios do estudo que estão no computador de cálculo (Cálculos, Acompanhamento, Dados).
export const liveSends = (pipes, projectUid) => (pipes || []).filter((p) => p.project_uid === projectUid && sendStatusLabel(p));

// L-4: o que dizer onde antes aparecia "Ainda não há resultados: falta calcular" depois de um envio. Olha só a
// R7 (G1): frase do resumo conforme quem confere o envio (campo ``follow`` da API, routes/pipeline.py: _with_follow).
// Venustas (#59 r1): a frase começa pelo rótulo do envio (sendStatusLabel), o mesmo da tarefa na mesma tela; antes, com
// fila e já rodando, a Visão geral dizia "na fila" no próximo passo e "calculando" na tarefa.
export const FOLLOW_NOTES = {
  auto: "O PolyCalc confere o andamento sozinho, a cada poucos minutos; os resultados aparecem aqui quando ele terminar.",
  stopped: "O PolyCalc parou de acompanhar sozinho. Abra o envio e clique em Atualizar andamento.",
  off: "O PolyCalc não confere sozinho; para ver o andamento, abra o envio e clique em Atualizar andamento.",
  queue: "Sem o e-mail da fila ou a consulta automática ligados (Avançado → Ambiente), o PolyCalc pode não ver sozinho que o cálculo terminou; para ver o andamento, abra o envio e clique em Atualizar andamento.",
  // Venustas (#57 r2): perfil apagado não é "na fila": sem ele, nada confere.
  noprofile: "O PolyCalc não está conferindo este cálculo: não encontrei o perfil do computador de cálculo usado no envio. Recrie o perfil com o mesmo nome (Avançado → Ambiente), abra o envio e clique em Atualizar andamento. O cálculo pode continuar lá.",
};
// Venustas (#57 r2): a rede caiu ao trazer os resultados: o envio fica em "collecting" e ninguém volta a ele sozinho.
// Depois do rótulo "Trazendo resultados." (Venustas, #59 r1: a frase começa pelo rótulo).
export const COLLECTING_NOTE = "O cálculo terminou; se esta mensagem não mudar em alguns minutos, abra o envio e clique em Atualizar andamento.";

// Venustas (#59 r1): a tarefa "Preparação do envio" diz como o cálculo ficou também quando ele não está mais no
// computador de cálculo (antes, "Concluído" com o cálculo que falhou, e "Falhou" sem dizer que pode estar rodando).
export function sendOutcome(p) {
  if (!p || p.mode !== "remote") return null;
  const live = sendStatusLabel(p);
  if (live) return `${live.charAt(0).toLowerCase()}${live.slice(1)}`;
  if (sendUnconfirmed(p)) return "não confirmado, pode estar rodando";
  if (sendNotSent(p)) return "não começou";
  return { failed: "falhou", completed: "concluído", completed_with_warnings: "concluído com ressalva" }[p.status] || null;
}

// execução mais recente do estudo; null quando ela não muda a mensagem (sem execução, pacote, concluída).
export function lastSendState(pipes, projectUid) {
  const last = (pipes || []).filter((p) => p.project_uid === projectUid)
    .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0];
  if (!last) return null;
  const base = { uid: last.uid, name: last.name };
  if (sendUnconfirmed(last)) {
    return { ...base, kind: "unconfirmed", title: "Conferir o último envio",
      note: "O pacote foi para o computador de cálculo, mas o início não foi confirmado: o cálculo pode estar rodando. Abra o envio e clique em Atualizar andamento antes de enviar de novo." };
  }
  if (sendNotSent(last)) {
    return { ...base, kind: "not_sent", title: "O último envio não começou", note: "Abra o envio para ver o motivo." };
  }
  if (last.mode === "remote" && last.remote_job_id && REMOTE_LIVE.includes(last.status)) {
    // R7 (G1): sem fila, o vigia do servidor segue o envio sozinho e esta tela se relê (app.js: watchSend). Com fila,
    // o fim vem pelo e-mail do escalonador ou pela consulta automática de Ambiente, se ligados: a frase não promete
    // mais que isso (Venustas, #57 r1). Parado ou sem vigia, só o botão confere.
    const tail = last.status === "collecting" ? COLLECTING_NOTE : FOLLOW_NOTES[last.follow] || FOLLOW_NOTES.off;
    return { ...base, kind: "remote", title: "Acompanhar o cálculo", note: `${sendStatusLabel(last)}. ${tail}` };
  }
  if (last.status === "failed") {
    return { ...base, kind: "failed", title: "O último cálculo falhou", note: "Abra a execução para ver o motivo e o que fazer." };
  }
  return null;
}
