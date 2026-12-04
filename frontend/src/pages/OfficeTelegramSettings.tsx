import { type FormEvent, useEffect, useState } from "react";
import { ApiError } from "../http";
import { getOfficeTelegram, saveOfficeTelegram } from "../managementApi";
import type { OfficeTelegramSettings as TelegramSettings } from "../types";

const statuses: Record<TelegramSettings["status"], string> = {
  unconfigured: "ربات ثبت نشده است",
  stopped: "غیرفعال",
  waiting: "در انتظار سرویس ربات",
  starting: "در حال اتصال",
  running: "در حال اجرا",
  error: "خطا در اتصال",
};

function TelegramForm({ officeId, onSignedOut }: { officeId: number; onSignedOut: () => void }) {
  const [settings, setSettings] = useState<TelegramSettings | null>(null);
  const [token, setToken] = useState("");
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [saved, setSaved] = useState(false);
  const active = enabled ?? (settings?.status === "unconfigured" ? true : settings?.enabled ?? false);

  useEffect(() => {
    if (saving) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const current = await getOfficeTelegram(officeId, controller.signal);
        if (!controller.signal.aborted) {
          setSettings(current);
          setLoadError("");
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.status === 401) {
          onSignedOut();
          return;
        }
        setLoadError("دریافت وضعیت ربات انجام نشد. در حال تلاش مجدد…");
      }
      if (!controller.signal.aborted) timer = setTimeout(refresh, 3000);
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [officeId, onSignedOut, saving]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || !settings) return;
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      setSettings(await saveOfficeTelegram(officeId, token.trim(), active));
      setToken("");
      setEnabled(null);
      setSaved(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onSignedOut();
      else setError(err instanceof ApiError ? err.message : "ذخیرهٔ تنظیمات تلگرام انجام نشد.");
    } finally {
      setSaving(false);
    }
  }

  if (!settings) return <p role="status" className="mt-3 text-sm text-ink/70">{loadError || "در حال دریافت تنظیمات تلگرام…"}</p>;

  return (
    <form className="mt-3 space-y-3" aria-label="تنظیمات تلگرام" onSubmit={save}>
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        {settings.username && (
          <a className="min-w-0 text-pine underline" href={`https://t.me/${settings.username}`} target="_blank" rel="noreferrer">
            {settings.name} <bdi dir="ltr">@{settings.username}</bdi>
          </a>
        )}
        <p role="status" className="text-ink/70">{statuses[settings.status]}</p>
      </div>
      {settings.last_error && <p className="text-sm text-danger">{settings.last_error}</p>}
      {loadError && <p role="status" className="text-sm text-danger">{loadError}</p>}
      <label className="block text-sm">
        توکن ربات
        <input
          type="password"
          autoComplete="new-password"
          dir="ltr"
          maxLength={160}
          value={token}
          disabled={saving}
          placeholder={settings.username ? "برای تعویض، توکن جدید را وارد کنید" : undefined}
          onChange={(event) => {
            setToken(event.target.value);
            setSaved(false);
          }}
          className="mt-2 block w-full rounded-2xl border border-line px-4 py-3"
        />
      </label>
      <label className="flex min-h-11 items-center gap-3 text-sm">
        <input type="checkbox" className="h-5 w-5 accent-pine" checked={active} disabled={saving}
          onChange={(event) => {
            setEnabled(event.target.checked);
            setSaved(false);
          }} />
        ربات فعال باشد
      </label>
      <button
        type="submit"
        disabled={saving || (!token.trim() && (enabled === null || enabled === settings.enabled))}
        className="rounded-full bg-pine px-5 py-2 text-white disabled:opacity-50"
      >
        {saving ? "در حال بررسی…" : active ? "ذخیره و فعال‌سازی" : "ذخیره تغییرات"}
      </button>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {saved && <p role="status" className="text-sm text-pine">تنظیمات ربات ذخیره شد.</p>}
    </form>
  );
}

export function OfficeTelegramSettings({ officeId, onSignedOut }: { officeId: number; onSignedOut: () => void }) {
  const [open, setOpen] = useState(false);

  return (
    <details className="mt-4 rounded-2xl border border-line px-4 py-2" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="flex cursor-pointer items-center text-sm font-medium text-pine">تنظیمات تلگرام</summary>
      {open && <TelegramForm officeId={officeId} onSignedOut={onSignedOut} />}
    </details>
  );
}
