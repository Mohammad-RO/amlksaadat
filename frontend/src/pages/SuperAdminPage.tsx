import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, clearToken, createOffice, listOffices } from "../api";
import type { Office } from "../types";

export function SuperAdminPage() {
  const navigate = useNavigate();
  const [offices, setOffices] = useState<Office[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    listOffices().then(setOffices)
      .catch(() => setError("خواندن فهرست دفترها انجام نشد."))
      .finally(() => setLoading(false));
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setError("");
    setNotice("");
    setSaving(true);
    try {
      const office = await createOffice(String(data.get("name")), String(data.get("username")), String(data.get("password")));
      setOffices((previous) => [...previous, office]);
      setNotice(`دفتر «${office.name}» و حساب مدیر آن ایجاد شد.`);
      form.reset();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ایجاد دفتر انجام نشد.");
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
            <label>نام کاربری مدیر<input name="username" dir="auto" className={inputStyle} maxLength={120} autoComplete="off" required /></label>
            <label>رمز عبور مدیر<input name="password" dir="ltr" type="password" className={inputStyle} minLength={8} maxLength={256} autoComplete="new-password" required /></label>
            <button disabled={saving || loading} className="justify-self-start rounded-full bg-pine px-5 py-2 text-white disabled:opacity-50">ایجاد دفتر</button>
          </form>
          {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
          {notice && <p role="status" className="mt-4 text-pine">{notice}</p>}
        </section>
        <section className="rounded-3xl bg-white p-6 shadow-sm">
          <h2 className="mb-4 text-lg font-semibold">دفترهای املاک</h2>
          {loading ? <p>در حال خواندن دفترها…</p> : (
            <table className="w-full text-right text-sm">
              <thead><tr><th className="p-3">نام دفتر</th><th className="p-3">نام کاربری مدیر</th></tr></thead>
              <tbody>{offices.map((office) => <tr key={office.id} className="border-t border-line"><td className="p-3">{office.name}</td><td className="p-3">{office.username}</td></tr>)}</tbody>
            </table>
          )}
        </section>
      </div>
    </main>
  );
}
