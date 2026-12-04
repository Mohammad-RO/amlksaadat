import { FormEvent, useEffect, useId, useRef, useState } from "react";
import { ApiError } from "../http";
import { ChevronIcon } from "../icons";
import { createOffice, listOffices, logoutSuperadmin, updateOffice } from "../managementApi";
import { mobileFormatError, normalizeRegisteredMobile } from "../mobile";
import type { Office } from "../types";
import { OfficeTelegramSettings } from "./OfficeTelegramSettings";

const inputStyle = "block w-full rounded-2xl border border-line px-4 py-3 focus:border-pine";
const unaddedPhoneError = "برای ثبت شماره‌ای که نوشته‌اید، اول «اضافه کردن» را بزنید.";

function PhoneBoxes({ phones, disabled, onRemove }: {
  phones: string[];
  disabled?: boolean;
  onRemove?: (phone: string) => void;
}) {
  if (phones.length === 0) return null;

  return (
    <ul aria-label="شماره‌های مدیران" className="flex flex-wrap gap-2 text-sm text-ink">
      {phones.map((phone) => (
        <li key={phone} className="flex max-w-full items-center gap-3 rounded-md border border-line bg-panel-tint px-3 py-2">
          <bdi dir="ltr">{phone}</bdi>
          {onRemove && (
            <button type="button" disabled={disabled} aria-label={`حذف شماره ${phone}`} className="text-danger underline disabled:opacity-50" onClick={() => onRemove(phone)}>
              حذف
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}

function OfficePhoneField({ phones, disabled, onChange }: {
  phones: string[];
  disabled: boolean;
  onChange: (phones: string[]) => void;
}) {
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");

  function addPhone() {
    const phone = normalizeRegisteredMobile(draft);
    if (!phone) {
      setError(mobileFormatError);
    } else if (phones.includes(phone)) {
      setError("این شماره در فهرست همین دفتر وجود دارد.");
    } else if (phones.length >= 50) {
      setError("برای هر دفتر حداکثر ۵۰ شماره می‌توان ثبت کرد.");
    } else {
      onChange([...phones, phone]);
      setDraft("");
      setError("");
    }
    input.current?.focus();
  }

  return (
    <div className="space-y-2">
      <label htmlFor={inputId} className="block">شماره موبایل مدیران</label>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <input
          ref={input}
          id={inputId}
          name="pending_phone"
          className={`${inputStyle} sm:flex-1`}
          type="tel"
          dir="ltr"
          autoComplete="off"
          maxLength={32}
          placeholder="09121234567"
          aria-invalid={Boolean(error)}
          aria-describedby={error ? `${inputId}-error` : undefined}
          value={draft}
          readOnly={disabled}
          onChange={(event) => {
            setDraft(event.target.value);
            setError("");
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (!disabled) addPhone();
            }
          }}
        />
        <button type="button" disabled={disabled} className="shrink-0 rounded-full border border-line px-4 py-3 text-sm text-pine disabled:opacity-50" onClick={addPhone}>
          اضافه کردن
        </button>
      </div>
      {error && <p id={`${inputId}-error`} role="alert" className="text-sm text-danger">{error}</p>}
      <PhoneBoxes
        phones={phones}
        disabled={disabled}
        onRemove={(phone) => {
          onChange(phones.filter((item) => item !== phone));
          setError("");
        }}
      />
    </div>
  );
}

export function SuperAdminPage({ onSignedOut }: { onSignedOut: () => void }) {
  const [offices, setOffices] = useState<Office[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [newPhones, setNewPhones] = useState<string[]>([]);
  const [newDescriptionTemplateEnabled, setNewDescriptionTemplateEnabled] = useState(false);
  const [editingOfficeId, setEditingOfficeId] = useState<number | null>(null);
  const [editedName, setEditedName] = useState("");
  const [editedPhones, setEditedPhones] = useState<string[]>([]);
  const [editedDescriptionTemplateEnabled, setEditedDescriptionTemplateEnabled] = useState(false);
  const [editError, setEditError] = useState("");
  const [editNotice, setEditNotice] = useState("");
  useEffect(() => {
    listOffices().then(setOffices)
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 401) onSignedOut();
        else setError("خواندن فهرست دفترها انجام نشد.");
      })
      .finally(() => setLoading(false));
  }, [onSignedOut]);

  async function logout() {
    setSigningOut(true);
    setError("");
    try {
      await logoutSuperadmin();
      onSignedOut();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "خروج از پنل انجام نشد. دوباره تلاش کنید.");
      setSigningOut(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    setNotice("");
    if (String(data.get("pending_phone") ?? "").trim()) {
      setError(unaddedPhoneError);
      return;
    }
    if (newPhones.length === 0) {
      setError("دست‌کم یک شماره موبایل مدیر وارد کنید.");
      return;
    }
    const telegramBotToken = String(data.get("telegram_bot_token") ?? "").trim();
    if (!telegramBotToken) {
      setError("توکن ربات تلگرام را وارد کنید.");
      return;
    }
    setError("");
    setSaving(true);
    try {
      const office = await createOffice(String(data.get("name")), newPhones, newDescriptionTemplateEnabled, telegramBotToken);
      setOffices((previous) => [...previous, office]);
      setNotice(`دفتر «${office.name}» و ربات تلگرام آن ثبت شدند.`);
      setNewPhones([]);
      setNewDescriptionTemplateEnabled(false);
      form.reset();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onSignedOut();
      else setError(err instanceof ApiError ? err.message : "ایجاد دفتر انجام نشد.");
    } finally {
      setSaving(false);
    }
  }

  async function saveOffice(event: FormEvent<HTMLFormElement>, office: Office) {
    event.preventDefault();
    if (saving) return;
    const name = editedName.trim();
    if (!name) {
      setEditError("نام دفتر را وارد کنید.");
      return;
    }
    const data = new FormData(event.currentTarget);
    if (String(data.get("pending_phone") ?? "").trim()) {
      setEditError(unaddedPhoneError);
      return;
    }
    setEditError("");
    setEditNotice("");
    setSaving(true);
    try {
      const updated = await updateOffice(office.id, name, editedPhones, editedDescriptionTemplateEnabled);
      setOffices((previous) => previous.map((entry) => entry.id === office.id ? updated : entry));
      setEditingOfficeId(null);
      setEditNotice(`اطلاعات دفتر «${updated.name}» به‌روز شد.`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onSignedOut();
      else setEditError(err instanceof ApiError ? err.message : "ذخیرهٔ اطلاعات دفتر انجام نشد.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="app-scene min-h-dvh px-4 py-5 sm:py-8" dir="rtl">
      <div className="mx-auto max-w-4xl space-y-6">
        <header className="flex items-center justify-between gap-3">
          <h1 className="text-xl font-bold text-pine">مدیریت سامانه</h1>
          <button className="rounded-full border border-line bg-white px-5 py-2 disabled:opacity-50" onClick={logout} disabled={saving || signingOut}>خروج</button>
        </header>
        <section className="min-w-0 rounded-3xl bg-white p-4 shadow-sm sm:p-6">
          <h2 className="mb-4 text-lg font-semibold">ایجاد دفتر املاک</h2>
          <form onSubmit={submit} className="grid gap-4">
            <label>نام دفتر<input name="name" className={`mt-2 ${inputStyle}`} maxLength={120} readOnly={saving} required /></label>
            <OfficePhoneField
              phones={newPhones}
              disabled={saving}
              onChange={(phones) => {
                setNewPhones(phones);
                setError("");
              }}
            />
            <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
              <input
                type="checkbox"
                className="h-5 w-5 shrink-0 accent-pine"
                checked={newDescriptionTemplateEnabled}
                disabled={saving}
                onChange={(event) => setNewDescriptionTemplateEnabled(event.target.checked)}
              />
              تنظیم قالب توضیحات
            </label>
            <label className="block">
              توکن ربات تلگرام
              <input
                name="telegram_bot_token"
                type="password"
                dir="ltr"
                autoComplete="new-password"
                maxLength={160}
                readOnly={saving}
                required
                className={`mt-2 ${inputStyle}`}
              />
            </label>
            <button disabled={saving || loading} className="rounded-full bg-pine px-5 py-2 text-white disabled:opacity-50 sm:justify-self-start">ایجاد دفتر</button>
          </form>
          {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
          {notice && <p role="status" className="mt-4 text-pine">{notice}</p>}
        </section>
        <details className="group min-w-0 rounded-3xl bg-white p-4 shadow-sm sm:p-6">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-lg font-semibold [&::-webkit-details-marker]:hidden">
            دفترهای املاک
            <ChevronIcon className="h-5 w-5 shrink-0 rotate-180 text-pine transition-transform group-open:rotate-0" />
          </summary>
          <div className="mt-4">
            {loading ? <p>در حال خواندن دفترها…</p> : (
              <ul className="divide-y divide-line">
                {offices.map((office) => (
                  <li key={office.id} className="py-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0 space-y-2">
                        <h3 className="font-medium">{office.name}</h3>
                        {editingOfficeId !== office.id && (office.admin_phones.length > 0
                          ? <PhoneBoxes phones={office.admin_phones} />
                          : <p className="text-sm text-ink/70">شماره‌ای برای ورود مدیر ثبت نشده است.</p>)}
                      </div>
                      <button
                        type="button"
                        className="rounded-full border border-line px-4 py-2 text-sm text-pine disabled:opacity-50"
                        disabled={saving || editingOfficeId === office.id}
                        onClick={() => {
                          setEditError("");
                          setEditNotice("");
                          setEditedName(office.name);
                          setEditedPhones(office.admin_phones);
                          setEditedDescriptionTemplateEnabled(office.description_template_enabled);
                          setEditingOfficeId(office.id);
                        }}
                      >
                        ویرایش دفتر
                      </button>
                    </div>
                    {editingOfficeId === office.id && (
                      <form aria-label={`ویرایش دفتر ${office.name}`} className="mt-4 space-y-3" onSubmit={(event) => saveOffice(event, office)}>
                        <label className="block">
                          نام دفتر
                          <input
                            name="name"
                            className={`mt-2 ${inputStyle}`}
                            maxLength={120}
                            value={editedName}
                            readOnly={saving}
                            required
                            onChange={(event) => {
                              setEditedName(event.target.value);
                              setEditError("");
                            }}
                          />
                        </label>
                        <OfficePhoneField
                          phones={editedPhones}
                          disabled={saving}
                          onChange={(phones) => {
                            setEditedPhones(phones);
                            setEditError("");
                          }}
                        />
                        <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
                          <input
                            type="checkbox"
                            className="h-5 w-5 shrink-0 accent-pine"
                            checked={editedDescriptionTemplateEnabled}
                            disabled={saving}
                            onChange={(event) => {
                              setEditedDescriptionTemplateEnabled(event.target.checked);
                              setEditError("");
                            }}
                          />
                          تنظیم قالب توضیحات
                        </label>
                        <div className="flex flex-wrap gap-2">
                          <button disabled={saving} className="rounded-full bg-pine px-5 py-2 text-white disabled:opacity-50">ذخیره تغییرات</button>
                          <button type="button" disabled={saving} className="rounded-full border border-line px-5 py-2" onClick={() => setEditingOfficeId(null)}>انصراف</button>
                        </div>
                        {editError && <p role="alert" className="text-danger">{editError}</p>}
                      </form>
                    )}
                    <OfficeTelegramSettings officeId={office.id} onSignedOut={onSignedOut} />
                  </li>
                ))}
              </ul>
            )}
            {editNotice && <p role="status" className="mt-4 text-pine">{editNotice}</p>}
          </div>
        </details>
      </div>
    </main>
  );
}
