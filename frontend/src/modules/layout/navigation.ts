import type { User } from "../../shared/types";

type MenuItem = {
  routeName: string;
  label: string;
  permission: string;
  requiresNode?: boolean;
  worksWithoutRedmine?: boolean;
  viewForAllRoles?: boolean;
};

export type MenuGroup = {
  id: string;
  label: string;
  icon: string;
  direct?: boolean;
  items: MenuItem[];
};

const menuGroups: MenuGroup[] = [
  {
    id: "work",
    label: "Work",
    icon: "M8 5V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v1M3 10a20 20 0 0 0 18 0M12 12v2M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Z",
    items: [
      { routeName: "detail", label: "Ticket Detail", permission: "ticket_detail" },
      { routeName: "sync", label: "Sync Ticket", permission: "ticket_sync" },
      { routeName: "logtime", label: "Logtime", permission: "logtime" },
      { routeName: "notes", label: "Notes", permission: "notes" },
      { routeName: "audit", label: "Audit Logs", permission: "audit" }
    ]
  },
  {
    id: "development",
    label: "Development",
    icon: "m8 6-6 6 6 6m8-12 6 6-6 6m-2-15-4 18",
    items: [
      { routeName: "pull-requests", label: "Create PR", permission: "pull_requests" },
      { routeName: "git-eol", label: "Fix EOL", permission: "git_eol", requiresNode: true, worksWithoutRedmine: true },
      { routeName: "build-source", label: "Build Source", permission: "build_source", requiresNode: true, worksWithoutRedmine: true }
    ]
  },
  {
    id: "documents",
    label: "Documents",
    icon: "M6 3h8l5 5v13H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm8 0v5h5M9 13h6m-6 4h6",
    items: [
      { routeName: "confluence-preview", label: "Confluence Preview", permission: "confluence_preview", worksWithoutRedmine: true },
      { routeName: "document-translation", label: "Translate Docs", permission: "document_translation", requiresNode: true, worksWithoutRedmine: true }
    ]
  },
  {
    id: "contrack-rebuild",
    label: "ConTrack Rebuild",
    icon: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01",
    direct: true,
    items: [
      { routeName: "contrack-environments", label: "ConTrack Rebuild", permission: "contrack_environments", worksWithoutRedmine: true }
    ]
  },
  {
    id: "daily-report",
    label: "Daily Report",
    icon: "M6 3h12a1 1 0 0 1 1 1v17H5V4a1 1 0 0 1 1-1ZM9 8h6m-6 4h6m-6 4h3",
    direct: true,
    items: [
      { routeName: "daily-report", label: "Daily Report", permission: "daily_report", worksWithoutRedmine: true, viewForAllRoles: true }
    ]
  }
];

const menuByRoute = new Map(
  menuGroups.flatMap((group) => group.items.map((item) => [item.routeName, item] as const))
);

const homeRouteOrder = [
  "detail", "sync", "pull-requests", "confluence-preview", "logtime", "notes", "audit",
  "contrack-environments", "git-eol", "build-source", "document-translation", "daily-report"
];

export function getMenuItem(routeName: unknown) {
  if (routeName === "contrack-masked-dump") return menuByRoute.get("contrack-environments");
  if (routeName === "daily-report-published") return menuByRoute.get("daily-report");
  return typeof routeName === "string" ? menuByRoute.get(routeName) : undefined;
}

export function hasMenuPermission(user: User, item: MenuItem) {
  return !!item.viewForAllRoles || user.role === "admin" || (user.permissions?.includes(item.permission) ?? false);
}

export function canEditDailyReport(user: User | null) {
  return !!user && (["admin", "pm", "pa"].includes(user.role) || (user.permissions?.includes("daily_report") ?? false));
}

export function visibleMenuGroups(user: User | null, hasRedmineKeys: boolean, nodeOnline: boolean) {
  if (!user) return [];
  return menuGroups
    .map((group) => ({
      ...group,
      items: group.items.filter((item) =>
        hasMenuPermission(user, item) &&
        (hasRedmineKeys || item.worksWithoutRedmine) &&
        (nodeOnline || !item.requiresNode)
      )
    }))
    .filter((group) => group.items.length > 0);
}

export function homeRouteName(user: User | null, hasRedmineKeys: boolean, nodeOnline = true) {
  if (!user) return "login";
  if (!hasRedmineKeys) return "settings";
  return homeRouteOrder.find((name) => {
    const item = menuByRoute.get(name);
    return item && hasMenuPermission(user, item) && (nodeOnline || !item.requiresNode);
  }) ?? "settings";
}
