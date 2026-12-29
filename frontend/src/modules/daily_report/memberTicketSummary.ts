import type { MemberWorkItem } from "./api";

export type MemberTicketSummary = {
  key: string;
  assignee: string | null;
  ticketKey: string;
  aliases: string[];
  title: string | null;
  ticketStatus: string | null;
  status: MemberWorkItem["status"];
  taskCount: number;
  counts: Record<MemberWorkItem["status"], number>;
  items: MemberWorkItem[];
};

export function summarizeMemberTickets(items: MemberWorkItem[]): MemberTicketSummary[] {
  const grouped = new Map<string, MemberTicketSummary>();
  for (const item of items) {
    const key = JSON.stringify([item.assignee, item.ticket_key]);
    if (!grouped.has(key)) grouped.set(key, {
      key, assignee: item.assignee, ticketKey: item.ticket_key, aliases: item.aliases,
      title: item.ticket_title, ticketStatus: item.ticket_status, status: "pending", taskCount: 0,
      counts: { in_progress: 0, pending: 0, uncompared: 0 }, items: []
    });
    const group = grouped.get(key)!;
    group.items.push(item);
    group.counts[item.status]++;
  }
  for (const group of grouped.values()) {
    group.status = group.counts.in_progress ? "in_progress" : group.counts.uncompared ? "uncompared" : "pending";
    group.taskCount = new Set(group.items.filter(item => item.kind === "task").map(item => item.task_key || item.key)).size;
  }
  return [...grouped.values()];
}

export type MemberTicketGroup = {
  key: string;
  assignee: string | null;
  tickets: MemberTicketSummary[];
};

export function groupTicketsByMember(tickets: MemberTicketSummary[]): MemberTicketGroup[] {
  const members = new Map<string | null, MemberTicketGroup>();
  for (const ticket of tickets) {
    if (!members.has(ticket.assignee)) members.set(ticket.assignee, {
      key: JSON.stringify(ticket.assignee), assignee: ticket.assignee, tickets: []
    });
    members.get(ticket.assignee)!.tickets.push(ticket);
  }
  return [...members.values()];
}
