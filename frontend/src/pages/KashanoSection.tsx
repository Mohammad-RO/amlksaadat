import { FormEvent, useEffect, useState } from "react";
import { ApiError, deleteKashanoData, getKashanoStatus, saveKashanoSettings, startKashanoSync } from "../api";
import { CalendarIcon, ChartIcon, ChevronIcon, RefreshIcon } from "../icons";
import type { Agent, KashanoSettings, KashanoStatus } from "../types";

const months = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"];
const todayParts = new Intl.DateTimeFormat("en-US-u-ca-persian", {
  year: "numeric", month: "numeric", day: "numeric", timeZone: "Asia/Tehran",
}).formatToParts(new Date());
const currentYear = Number(todayParts.find((part) => part.type === "year")?.value);
const currentMonth = Number(todayParts.find((part) => part.type === "month")?.value);
const currentDay = Number(todayParts.find((part) => part.type === "day")?.value);
const today = ["year", "month", "day"].map((type) => todayParts.find((part) => part.type === type)?.value.padStart(2, "0")).join("/");
const empty: KashanoSettings = { url: "https://www.kashano.ir/", username: "", password: "", start_date: today, consultant_id: null };
const number = (value: number) => value.toLocaleString("fa-IR");

function daysInMonth(year: number, month: number) {
  if (month <= 6) return 31;
  if (month < 12) return 30;
  return [1, 5, 9, 13, 17, 22, 26, 30].includes(year % 33) ? 30 : 29;
}

function fromStatus(status: KashanoStatus): KashanoSettings {
  return { url: status.url, username: status.username, password: "", start_date: status.start_date || today, consultant_id: status.consultant_id };
}

function JalaliDate({ value, onChange, disabled }: { value: string; onChange: (value: string) => void; disabled: boolean }) {
  const [year, month, day] = value.split("/").map(Number);
  const days = year === currentYear && month === currentMonth ? currentDay : daysInMonth(year, month);
  function change(y: number, m: number, d: number) {
    const selectedMonth = y === currentYear ? Math.min(m, currentMonth) : m;
    const lastDay = y === currentYear && selectedMonth === currentMonth ? currentDay : daysInMonth(y, selectedMonth);
    onChange(`${y}/${String(selectedMonth).padStart(2, "0")}/${String(Math.min(d, lastDay)).padStart(2, "0")}`);
  }
  const field = "min-w-0 rounded-xl border border-panel-line bg-panel-tint px-2 py-2.5 text-sm outline-none focus:border-pine";
  return (
    <div className="grid grid-cols-3 gap-2" role="group" aria-label="تاریخ شروع شمسی">
      <select className={field} aria-label="روز" value={day} disabled={disabled} onChange={(e) => change(year, month, Number(e.target.value))}>
        {Array.from({ length: days }, (_, i) => <option value={i + 1} key={i}>{number(i + 1)}</option>)}
      </select>
      <select className={field} aria-label="ماه" value={month} disabled={disabled} onChange={(e) => change(year, Number(e.target.value), day)}>
        {months.map((label, index) => <option key={label} value={index + 1} disabled={year === currentYear && index >= currentMonth}>{label}</option>)}
      </select>
      <select className={field} aria-label="سال" value={year} disabled={disabled} onChange={(e) => change(Number(e.target.value), month, day)}>
        {Array.from({ length: Math.max(currentYear - 1300 + 1, 1) }, (_, index) => currentYear - index)
          .map((y) => <option value={y} key={y}>{number(y)}</option>)}
      </select>
    </div>
  );
}

export function KashanoSection({ agents }: { agents: Agent[] }) {
  const [status, setStatus] = useState<KashanoStatus | null>(null);
  const [draft, setDraft] = useState<KashanoSettings>(empty);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(true);
  const [reportOpen, setReportOpen] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    getKashanoStatus(controller.signal).then((value) => {
      setError("");
      setStatus(value);
      setDraft(fromStatus(value));
      setSettingsOpen(!value.password_saved);
    }).catch((err: unknown) => {
      if (!controller.signal.aborted) setError(err instanceof ApiError ? err.message : "اطلاعات کاشانو دریافت نشد.");
    });
    return () => controller.abort();
  }, [reload]);

  useEffect(() => {
    if (!status?.running) return;
    const controller = new AbortController();
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await getKashanoStatus(controller.signal);
        if (!active) return;
        setStatus(next);
        if (!next.running) { setReportOpen(true); return; }
      } catch (err) {
        if (!active) return;
        setError(err instanceof ApiError ? err.message : "ارتباط با وضعیت بروزرسانی برقرار نشد.");
      }
      if (active) timer = setTimeout(poll, 2200);
    }
    timer = setTimeout(poll, 1500);
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [status?.running]);

  const locked = busy || !status || status.running;
  const changed = !!status && (draft.url !== status.url || draft.username !== status.username ||
    draft.start_date !== status.start_date || draft.consultant_id !== status.consultant_id || !!draft.password);
  const ready = !!status?.password_saved && !!status.start_date;
  const inputStyle = "w-full rounded-2xl border border-panel-line bg-panel-tint px-4 py-3 text-sm outline-none focus:border-pine disabled:opacity-70";
  function update<K extends keyof KashanoSettings>(key: K, value: KashanoSettings[K]) {
    setDraft((previous) => ({ ...previous, [key]: value }));
    setNotice("");
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (locked) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const next = await saveKashanoSettings({ ...draft, url: draft.url.trim(), username: draft.username.trim(), password: draft.password || undefined });
      setStatus(next);
      setDraft(fromStatus(next));
      setSettingsOpen(false);
      setNotice("تنظیمات کاشانو ثبت شد.");
    } catch (err) { setError(err instanceof ApiError ? err.message : "ثبت تنظیمات انجام نشد."); }
    finally { setBusy(false); }
  }

  async function refresh() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setStatus(await startKashanoSync());
      setReportOpen(false);
    }
    catch (err) { setError(err instanceof ApiError ? err.message : "بروزرسانی شروع نشد."); }
    finally { setBusy(false); }
  }

  async function remove() {
    if (!window.confirm("همه آگهی‌های کاشانو این دفتر از بات تلگرام حذف شوند؟")) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setStatus(await deleteKashanoData());
      setNotice("آگهی‌های کاشانو حذف شدند.");
    }
    catch (err) { setError(err instanceof ApiError ? err.message : "حذف اطلاعات انجام نشد."); }
    finally { setBusy(false); }
  }

  const report = status?.report;
  const reportStats = report ? [
    ["آگهی‌های بررسی‌شده", report.total], ["جدید", report.added], ["بروزشده", report.updated],
    ["بدون تغییر", report.unchanged], ["حذف‌شده", report.removed], ["خارج از دسته‌بندی", report.skipped],
    ["خطا", report.failed], ["هشدار تصاویر", report.image_warnings], ["هشدار هوش مصنوعی", report.llm_warnings],
  ] as const : [];

  return (
    <section className="mt-6 space-y-4 sm:space-y-5" aria-label="آگهی‌های کاشانو">
      {error && (
        <div role="alert" className="rounded-2xl bg-red-50 px-4 py-3 text-sm text-danger">
          {error}
          {!status && <button className="ms-3 underline" onClick={() => setReload((count) => count + 1)}>تلاش مجدد</button>}
        </div>
      )}
      {notice && <p role="status" className="rounded-2xl bg-green-50 px-4 py-3 text-sm text-pine">{notice}</p>}
      <div className="overflow-hidden rounded-[28px] bg-white shadow-sm">
        <button type="button" className="flex w-full items-center justify-between gap-4 px-5 py-5 text-start font-bold" aria-expanded={settingsOpen} onClick={() => setSettingsOpen(!settingsOpen)}>
          <span>لینک و تنظیمات کاشانو</span>
          <span className="flex items-center gap-1 text-sm font-normal text-ink/50">
            {settingsOpen ? "بستن" : "باز کردن"}
            <ChevronIcon className={`h-4 w-4 ${settingsOpen ? "rotate-180" : ""}`} />
          </span>
        </button>
        {settingsOpen && (
          <form onSubmit={save} className="grid gap-4 border-t border-panel-line p-5 sm:grid-cols-2">
            <label className="space-y-2 sm:col-span-2">
              <span className="block text-sm font-medium">لینک کاشانو</span>
              <input type="url" dir="ltr" className={inputStyle} value={draft.url} required disabled={locked} onChange={(e) => update("url", e.target.value)} />
            </label>
            <label className="space-y-2">
              <span className="block text-sm font-medium">نام کاربری کاشانو</span>
              <input type="tel" dir="ltr" className={inputStyle} autoComplete="off" value={draft.username} required disabled={locked} onChange={(e) => update("username", e.target.value)} />
            </label>
            <label className="space-y-2">
              <span className="block text-sm font-medium">رمز عبور</span>
              <input
                type="password" dir="ltr" className={inputStyle} autoComplete="new-password"
                placeholder={status?.password_saved ? "رمز ذخیره شده است" : "رمز حساب کاشانو"}
                value={draft.password || ""} required={!status?.password_saved || draft.username !== status.username}
                disabled={locked} onChange={(e) => update("password", e.target.value)}
              />
            </label>
            <div className="space-y-2">
              <span className="block text-sm font-medium">تاریخ شروع دریافت آگهی‌ها</span>
              <JalaliDate value={draft.start_date} onChange={(v) => update("start_date", v)} disabled={locked} />
              <p className="text-xs leading-6 text-ink/55">آگهی‌های ثبت‌شده از این تاریخ تا روز بروزرسانی بررسی می‌شوند.</p>
            </div>
            <label className="space-y-2">
              <span className="block text-sm font-medium">مشاور مسئول آگهی‌ها</span>
              <select className={inputStyle} value={draft.consultant_id ?? ""} disabled={locked} onChange={(e) => update("consultant_id", e.target.value ? Number(e.target.value) : null)}>
                <option value="">مدیر دفتر</option>
                {agents.filter((agent) => agent.is_active).map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
              </select>
            </label>
            <button type="submit" disabled={locked || !changed} className="justify-self-start rounded-full bg-pine px-6 py-3 text-sm text-white shadow-sm hover:bg-pine-dark disabled:opacity-40 sm:col-span-2">
              {busy ? "در حال انجام…" : "ثبت تنظیمات"}
            </button>
          </form>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" onClick={refresh} disabled={locked || !ready || changed} className="flex items-center gap-2 rounded-full bg-pine px-5 py-3 text-sm text-white shadow-sm disabled:opacity-40"><RefreshIcon className={`h-4 w-4 ${status?.running ? "animate-spin" : ""}`} />بروزرسانی</button>
        <span className="flex items-center gap-2 rounded-full bg-white px-4 py-3 text-sm text-ink/65 shadow-sm"><CalendarIcon className="h-4 w-4 text-pine" />آخرین بروزرسانی {status?.last_sync_at || "—"}</span>
        <span className="rounded-full bg-white px-4 py-3 text-sm text-ink/65 shadow-sm">آگهی‌های فعال {number(status?.active_count || 0)}</span>
        <button type="button" disabled={locked || !status?.active_count} onClick={remove} className="mr-auto rounded-full bg-danger px-5 py-3 text-sm text-white shadow-sm disabled:opacity-40">حذف اطلاعات</button>
      </div>
      {!!status?.message && (
        <div role="status" className={`rounded-2xl px-4 py-3 text-sm leading-7 ${status.phase === "failed" ? "bg-red-50 text-danger" : "bg-white text-ink/75"}`}>
          <p>{status.message}</p>
          {status.running && (status.total > 0 ? <>
            <progress className="mt-2 h-2 w-full accent-pine" value={status.progress} max={status.total} />
            <span className="text-xs">{number(status.progress)} از {number(status.total)}</span>
          </> : status.progress > 0 && <p className="text-xs">{number(status.progress)} فایل خوانده شد</p>)}
        </div>
      )}
      <div className="overflow-hidden rounded-[28px] bg-white shadow-sm">
        <button type="button" className="flex w-full items-center justify-between gap-4 px-5 py-5 text-start font-bold" aria-expanded={reportOpen} onClick={() => setReportOpen(!reportOpen)}>
          <span className="flex items-center gap-2"><ChartIcon className="h-5 w-5 text-pine" />گزارش آخرین بروزرسانی</span>
          <span className="flex items-center gap-1 text-sm font-normal text-ink/50">
            {reportOpen ? "بستن" : "باز کردن"}
            <ChevronIcon className={`h-4 w-4 ${reportOpen ? "rotate-180" : ""}`} />
          </span>
        </button>
        {reportOpen && (
          <div className="space-y-4 border-t border-panel-line p-5 text-sm leading-7">
            {report ? <>
              <p className={report.complete ? "text-pine" : "text-danger"}>
                {report.complete ? "بروزرسانی کامل" : "بروزرسانی ناتمام است. اطلاعات قبلی محفوظ است."}
              </p>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                {reportStats.map(([label, count]) => (
                  <div key={label} className="rounded-2xl border border-panel-line bg-panel-tint p-3">
                    <p className="text-ink/65">{label}</p>
                    <strong className="text-lg">{number(count)}</strong>
                  </div>
                ))}
              </div>
              <p className="text-ink/55">مدت بروزرسانی {number(report.duration_seconds)} ثانیه</p>
              {report.skipped_types.length > 0 && (
                <div className="text-ink/65">
                  <p>دسته‌های خارج از محدوده یا نامشخص</p>
                  <ul className="list-disc space-y-1 ps-5" dir="ltr">
                    {report.skipped_types.map((type) => <li key={type}>{type}</li>)}
                  </ul>
                </div>
              )}
              {report.errors.length > 0 && (
                <ul className="list-disc space-y-1 ps-5 text-danger">
                  {report.errors.map((item, index) => <li key={index}>{item}</li>)}
                </ul>
              )}
            </> : <p className="text-ink/55">هنوز گزارشی ثبت نشده است.</p>}
          </div>
        )}
      </div>
    </section>
  );
}
