import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, clearToken, createOffice, listOffices, updateOfficeAdminPhones } from "../api";
import type { Office } from "../types";

function phoneList(data: FormData) {
  return String(data.get("admin_phones") ?? "").split(/[\r\n,،]+/).map((phone) => phone.trim()).filter(Boolean);
}

export function SuperAdminPage() {
  const navigate = useNavigate();
  const [offices, setOffices] = useState<Office[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editingOfficeId, setEditingOfficeId] = useState<number | null>(null);
  const [editError, setEditError] = useState("");
  const [editNotice, setEditNotice] = useState("");
  useEffect(() => {
    listOffices().then(setOffices)
      .catch(() => setError("خواندن فهرست دفترها انجام نشد."))
      .finally(() => setLoading(false));
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const phones = phoneList(data);
    setNotice("");
    if (phones.length === 0) {
      setError("دست‌کم یک شماره موبایل مدیر وارد کنید.");
      return;
    }
    setError("");
    setSaving(true);
    try {
      const office = await createOffice(String(data.get("name")), phones);
      setOffices((previous) => [...previous, office]);
      setNotice(`دفتر «${office.name}» و شماره‌های مدیران آن ثبت شد.`);
      form.reset();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ایجاد دفتر انجام نشد.");
    } finally {
      setSaving(false);
    }
  }

  async function savePhones(event: FormEvent<HTMLFormElement>, office: Office) {
    event.preventDefault();
    const phones = phoneList(new FormData(event.currentTarget));
    setEditError("");
    setEditNotice("");
    setSaving(true);
    try {
      const updated = await updateOfficeAdminPhones(office.id, phones);
      setOffices((previous) => previous.map((entry) => entry.id === office.id ? updated : entry));
      setEditingOfficeId(null);
      setEditNotice(`شماره‌های مدیران دفتر «${office.name}» به‌روز شد.`);
    } catch (err) {
      setEditError(err instanceof ApiError ? err.message : "ذخیرهٔ شماره‌های مدیران انجام نشد.");
    } finally {
      setSaving(false);
    }
  }

  const inputStyle = "mt-2 block w-full rounded-2xl border border-line px-4 py-3 focus:border-pine";
  return (
    <main className="app-scene min-h-screen px-4 py-8" dir="rtl">
      <div className="mx-auto max-w-4xl space-y-6">
        <header className="flex items-center justify-between">
          <h1 className="text-xl font-bold text-pine">سوپرادمین</h1>
          <button className="rounded-full border border-line bg-white px-5 py-2" onClick={() => { clearToken(); navigate("/"); }}>خروج</button>
        </header>
        <section className="rounded-3xl bg-white p-6 shadow-sm">
          <h2 className="mb-4 text-lg font-semibold">ایجاد دفتر املاک</h2>
          <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
            <label className="sm:col-span-2">نام دفتر<input name="name" className={inputStyle} maxLength={120} required /></label>
            <label className="sm:col-span-2">
              شماره موبایل مدیران
              <textarea name="admin_phones" dir="ltr" className={inputStyle} rows={3} placeholder="0912xxxxxxx" required />
              <span className="mt-1 block text-sm text-ink/70">هر شماره را در یک خط وارد کنید.</span>
            </label>
            <button disabled={saving || loading} className="justify-self-start rounded-full bg-pine px-5 py-2 text-white disabled:opacity-50">ایجاد دفتر</button>
          </form>
          {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
          {notice && <p role="status" className="mt-4 text-pine">{notice}</p>}
        </section>
        <section className="rounded-3xl bg-white p-6 shadow-sm">
          <h2 className="mb-4 text-lg font-semibold">دفترهای املاک</h2>
          {loading ? <p>در حال خواندن دفترها…</p> : (
            <ul className="divide-y divide-line">
              {offices.map((office) => (
                <li key={office.id} className="py-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-2">
                      <h3 className="font-medium">{office.name}</h3>
                      {office.admin_phones.length > 0 ? (
                        <ul aria-label="شماره‌های مدیران" className="flex flex-wrap gap-2 text-sm text-ink/70">
                          {office.admin_phones.map((phone) => (
                            <li key={phone} className="rounded-full bg-pine/5 px-3 py-1"><bdi>{phone}</bdi></li>
                          ))}
                        </ul>
                      ) : <p className="text-sm text-ink/70">شماره‌ای برای ورود مدیر ثبت نشده است.</p>}
                    </div>
                    <button
                      type="button"
                      className="rounded-full border border-line px-4 py-2 text-sm text-pine disabled:opacity-50"
                      disabled={saving || editingOfficeId === office.id}
                      onClick={() => {
                        setEditError("");
                        setEditNotice("");
                        setEditingOfficeId(office.id);
                      }}
                    >
                      ویرایش شماره‌ها
                    </button>
                  </div>
                  {editingOfficeId === office.id && (
                    <form className="mt-4 space-y-3" onSubmit={(event) => savePhones(event, office)}>
                      <label className="block">
                        شماره موبایل مدیران
                        <textarea
                          name="admin_phones"
                          className={inputStyle}
                          dir="ltr"
                          rows={3}
                          defaultValue={office.admin_phones.join("\n")}
                          readOnly={saving}
                        />
                        <span className="mt-1 block text-sm text-ink/70">هر شماره را در یک خط وارد کنید.</span>
                      </label>
                      <div className="flex gap-2">
                        <button disabled={saving} className="rounded-full bg-pine px-5 py-2 text-white disabled:opacity-50">ذخیره شماره‌ها</button>
                        <button type="button" disabled={saving} className="rounded-full border border-line px-5 py-2" onClick={() => setEditingOfficeId(null)}>انصراف</button>
                      </div>
                      {editError && <p role="alert" className="text-danger">{editError}</p>}
                    </form>
                  )}
                </li>
              ))}
            </ul>
          )}
          {editNotice && <p role="status" className="mt-4 text-pine">{editNotice}</p>}
        </section>
      </div>
    </main>
  );
}
