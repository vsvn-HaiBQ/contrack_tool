import { translate, type ReportLanguage } from "./i18n";

export function reportPercent(value: number | null | undefined, language: ReportLanguage): string {
  if (value == null) return "—";
  if (value === 0) return translate(language, "Chưa tiến hành");
  return `${new Intl.NumberFormat(language === "vi" ? "vi-VN" : "ja-JP", { maximumFractionDigits: 0 }).format(value)}%`;
}

export function reportHours(value: number | null | undefined, language: ReportLanguage): string {
  return value == null ? "—" : `${new Intl.NumberFormat(language === "vi" ? "vi-VN" : "ja-JP", { maximumFractionDigits: 6 }).format(value)}h`;
}

export function reportHoursDelta(value: number | null | undefined, language: ReportLanguage): string {
  return value == null ? "—" : `${value > 0 ? "+" : ""}${reportHours(value, language)}`;
}
