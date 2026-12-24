import type { Editorial, Ticket } from "./api";

export const reportGroups = ["confirm", "active", "pending", "done"] as const;
export type ReportGroup = typeof reportGroups[number];
export const reportGroupLabels: Record<ReportGroup, string> = {
  confirm: "Ưu tiên confirm", active: "Đang tiến hành", pending: "Pending", done: "Đã xong"
};

export function statusKind(status: string | null | undefined) {
  const value = (status || "").trim().toLowerCase();
  if (["done", "closed", "resolved", "完了", "đã hoàn thành"].includes(value)) return "done";
  if (["pending", "blocked", "保留", "chờ"].includes(value)) return "pending";
  if (["new", "open", "not started", "未着手", "chưa bắt đầu"].includes(value)) return "new";
  return "active";
}

export function ticketGroup(ticket: Ticket, editorial?: Editorial): ReportGroup {
  if (editorial?.pinned) return "confirm";
  const kind = statusKind(ticket.status);
  return kind === "pending" || kind === "done" ? kind : "active";
}

export function compareReportTickets(a: Ticket, b: Ticket, editorials: Record<string, Editorial>) {
  const aEdit = editorials[a.key], bEdit = editorials[b.key];
  const aGroup = ticketGroup(a, aEdit), bGroup = ticketGroup(b, bEdit);
  const rank = reportGroups.indexOf(aGroup) - reportGroups.indexOf(bGroup);
  if (rank) return rank;
  // Keep new tickets below ongoing work and newly completed tickets above older completions.
  const sectionRank = (ticket: Ticket, group: ReportGroup) => group === "done" ? Number(!ticket.newly_done)
    : group === "active" ? Number(statusKind(ticket.status) === "new") : 0;
  return sectionRank(a, aGroup) - sectionRank(b, bGroup) || (aEdit?.position ?? 0) - (bEdit?.position ?? 0);
}
