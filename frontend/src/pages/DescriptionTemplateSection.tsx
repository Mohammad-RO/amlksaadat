import { type FormEvent, useEffect, useState } from "react";
import { ApiError, getDescriptionTemplate, updateDescriptionTemplate } from "../api";
import type { DescriptionTemplateSettings } from "../types";

export function DescriptionTemplateSection() {
  const [template, setTemplate] = useState<DescriptionTemplateSettings | null>(null);
  const [prompt, setPrompt] = useState("");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [pendingEnabled, setPendingEnabled] = useState<boolean | null>(null);
  const [savingPrompt, setSavingPrompt] = useState(false);
  const enabled = pendingEnabled ?? template?.llm_enabled ?? false;
  const saving = pendingEnabled !== null || savingPrompt;
  const promptChanged = template !== null && prompt !== template.system_prompt;

  useEffect(() => {
    const controller = new AbortController();
    getDescriptionTemplate(controller.signal)
      .then((settings) => {
        setTemplate(settings);
        setPrompt(settings.system_prompt);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) {
          setError(err instanceof ApiError ? err.message : "تنظیمات قالب توضیحات خوانده نشد.");
        }
      });
    return () => controller.abort();
  }, []);

  async function onToggle(nextEnabled: boolean) {
    setPendingEnabled(nextEnabled);
    setSaved(false);
    setError("");
    try {
      const settings = await updateDescriptionTemplate({ llm_enabled: nextEnabled });
      setTemplate(settings);
      if (!promptChanged) setPrompt(settings.system_prompt);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ذخیرهٔ وضعیت مدل زبانی انجام نشد.");
    } finally {
      setPendingEnabled(null);
    }
  }

  async function onSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!enabled || !promptChanged || saving) return;
    setSavingPrompt(true);
    setSaved(false);
    setError("");
    try {
      const settings = await updateDescriptionTemplate({ system_prompt: prompt });
      setTemplate(settings);
      setPrompt(settings.system_prompt);
      setSaved(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ذخیرهٔ پرامپت انجام نشد.");
    } finally {
      setSavingPrompt(false);
    }
  }

  return (
    <section className="mt-6 min-w-0 rounded-[28px] bg-white p-4 shadow-[0_10px_30px_rgba(40,90,50,0.06)] sm:p-5">
      {template ? (
        <form aria-label="تنظیم قالب توضیحات" onSubmit={onSave} className="space-y-4">
          <fieldset disabled={saving} className="min-w-0 space-y-4">
            <label className="flex items-center gap-3 font-medium">
              <input
                type="checkbox"
                role="switch"
                aria-describedby="description-template-help"
                className="h-5 w-5 shrink-0 accent-[#1f8a45]"
                checked={enabled}
                onChange={(event) => void onToggle(event.target.checked)}
              />
              تغییر متن توضیحات با هوش مصنوعی
            </label>
            <p id="description-template-help" className="text-sm leading-7 text-ink/70">
              ا غیرفعال‌کردن این گزینه،  متن توضیحات در اگهی دیوار بدون تغییر به ربات تلگرام ارسال میشود
            </p>
            {enabled && (
              <>
                <label className="block space-y-2 text-sm font-medium">
                  <span>پرامپت سیستم</span>
                  <textarea
                    className="block w-full resize-y rounded-2xl border border-line bg-[#f2f6f2] px-4 py-3 leading-7 outline-none focus:border-pine"
                    dir="auto"
                    rows={9}
                    required
                    value={prompt}
                    onChange={(event) => {
                      setPrompt(event.target.value);
                      setSaved(false);
                      setError("");
                    }}
                  />
                </label>
                <button
                  type="submit"
                  disabled={!promptChanged || saving}
                  className="w-full rounded-full bg-[#1f8a45] px-5 py-2.5 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
                >
                  ذخیره تغییرات
                </button>
              </>
            )}
          </fieldset>
        </form>
      ) : !error && (
        <p role="status" className="text-sm text-ink/70">در حال خواندن تنظیمات…</p>
      )}
      {error && <p role="alert" className="mt-3 rounded-2xl bg-red-50 px-4 py-3 text-sm text-danger">{error}</p>}
      {saving && <p role="status" className="mt-3 text-sm text-ink/70">در حال ذخیره…</p>}
      {saved && <p role="status" className="mt-3 text-sm text-pine">تغییرات ذخیره شد.</p>}
    </section>
  );
}
