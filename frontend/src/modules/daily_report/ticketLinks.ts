export function redmineTicketUrl(alias: string, hosts: Record<string, string | null | undefined>): string | null {
  const match = /^(JP|VN):([1-9]\d*)$/.exec(alias.trim());
  if (!match) return null;
  const host = hosts[match[1] === "JP" ? "redmine_jp_host" : "redmine_vn_host"]?.trim();
  if (!host) return null;
  try {
    const url = new URL(host);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
    url.pathname = `${url.pathname.replace(/\/+$/, "")}/issues/${match[2]}`;
    url.search = "";
    url.hash = "";
    return url.href;
  } catch { return null; }
}
