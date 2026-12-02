import { FormEvent, useState } from "react";
import { ApiError } from "../http";
import { loginSuperadmin } from "../managementApi";

const fieldClass = "mt-2 block w-full rounded-lg border border-slate-600 bg-slate-950/60 px-3 py-2.5 text-slate-100 outline-none focus:border-sky-300 focus:ring-1 focus:ring-sky-300";

export function SuperAdminLoginPage({ onLogin }: { onLogin: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    setError("");
    setBusy(true);
    try {
      await loginSuperadmin(String(data.get("password")));
      form.reset();
      onLogin();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ارتباط با سامانه برقرار نشد.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main dir="rtl" className="grid min-h-dvh place-items-center bg-slate-950 px-4 py-6 text-slate-100 [background-image:radial-gradient(ellipse_at_top_right,#203654,transparent_64%)] sm:py-10">
      <section className="w-full max-w-md rounded-xl border border-slate-700 bg-[#131e31] p-6 shadow-2xl sm:p-8">
        <h1 className="text-2xl font-bold">ورود به مدیریت سامانه</h1>
        <form className="mt-7 space-y-4" onSubmit={submit}>
          <label className="block text-sm">
            رمز عبور
            <input name="password" className={fieldClass} type="password" autoComplete="current-password" dir="ltr" maxLength={512} required readOnly={busy} />
          </label>
          {error && <p role="alert" className="rounded-lg bg-red-950/70 px-3 py-2 text-sm leading-7 text-red-100">{error}</p>}
          <button type="submit" disabled={busy} className="w-full rounded-lg bg-sky-200 px-4 py-3 font-semibold text-slate-950 hover:bg-sky-100 disabled:opacity-60">
            {busy ? "در حال بررسی…" : "ورود"}
          </button>
        </form>
      </section>
    </main>
  );
}
