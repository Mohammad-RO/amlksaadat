import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, loginAdmin, loginAgent, loginSuperadmin, selectAdminOffice, sendLoginOtp } from "../api";
import type { AdminOfficeSelection, Role } from "../types";

const loginModes = [
  { role: "admin", label: "مدیر دفتر" },
  { role: "agent", label: "مشاور خارج از پنل دیوار" },
  { role: "superadmin", label: "سوپرادمین" },
] as const;

type OtpChallenge = {
  id: string;
  expiresAt: number;
  resendAt: number;
};

function normalizeCode(value: string) {
  return value
    .replace(/[۰-۹]/g, (digit) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(digit)))
    .replace(/[٠-٩]/g, (digit) => String("٠١٢٣٤٥٦٧٨٩".indexOf(digit)))
    .replace(/[^0-9]/g, "")
    .slice(0, 6);
}

export function LoginPage() {
  const navigate = useNavigate();
  const [mode, setMode] = useState<Role>("admin");
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [challenge, setChallenge] = useState<OtpChallenge | null>(null);
  const [officeSelection, setOfficeSelection] = useState<AdminOfficeSelection | null>(null);
  const [officeId, setOfficeId] = useState("");
  const [now, setNow] = useState(Date.now);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"send" | "login" | null>(null);

  const expiresIn = challenge ? Math.max(0, Math.ceil((challenge.expiresAt - now) / 1000)) : 0;
  const resendIn = challenge ? Math.max(0, Math.ceil((challenge.resendAt - now) / 1000)) : 0;
  const needsOtp = mode !== "superadmin" && !challenge && !officeSelection;
  const actionLabel = needsOtp ? "دریافت کد پیامکی" : "ورود";

  useEffect(() => {
    if (!challenge) return;
    const end = Math.max(challenge.expiresAt, challenge.resendAt);
    const timer = window.setInterval(() => {
      const current = Date.now();
      setNow(current);
      if (current >= end) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [challenge]);

  function resetChallenge() {
    setChallenge(null);
    setCode("");
    setError("");
    setOfficeSelection(null);
    setOfficeId("");
  }

  function switchMode(nextMode: typeof mode) {
    if (nextMode === mode) return;
    resetChallenge();
    setMode(nextMode);
  }

  async function sendCode() {
    if (mode === "superadmin") return;
    setBusy("send");
    setError("");
    try {
      const result = await sendLoginOtp(mode, phone);
      const receivedAt = Date.now();
      setNow(receivedAt);
      setChallenge({
        id: result.challenge_id,
        expiresAt: receivedAt + result.expires_in * 1000,
        resendAt: receivedAt + result.resend_after * 1000,
      });
      setCode("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ارسال کد انجام نشد. دوباره تلاش کنید.");
      if (challenge && err instanceof ApiError && err.retryAfter > 0) {
        const receivedAt = Date.now();
        setNow(receivedAt);
        setChallenge({ ...challenge, resendAt: receivedAt + err.retryAfter * 1000 });
      }
    } finally {
      setBusy(null);
    }
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (needsOtp) {
      await sendCode();
      return;
    }
    if (challenge && (code.length !== 6 || Date.now() >= challenge.expiresAt)) return;
    setBusy("login");
    setError("");
    try {
      if (officeSelection) {
        await selectAdminOffice(Number(officeId), officeSelection.selection_token);
        navigate("/admin");
      } else if (mode === "admin" && challenge) {
        const result = await loginAdmin(phone, challenge.id, code);
        if ("selection_token" in result) {
          setOfficeSelection(result);
          setChallenge(null);
          setCode("");
        } else {
          navigate("/admin");
        }
      } else if (mode === "agent" && challenge) {
        await loginAgent(phone, challenge.id, code);
        navigate("/panel");
      } else if (mode === "superadmin") {
        await loginSuperadmin(username, password);
        navigate("/superadmin");
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ورود انجام نشد.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <main dir="ltr" className="grid min-h-screen lg:grid-cols-[1.1fr_0.9fr]">
      <section className="relative hidden overflow-hidden bg-pine text-sand lg:flex">
        <div className="pointer-events-none absolute -left-20 top-8 h-64 w-64 rounded-full bg-white/5" />
        <div className="pointer-events-none absolute -bottom-24 right-[-3rem] h-80 w-80 rounded-full bg-black/10" />
        <div className="relative flex w-full flex-col items-center justify-center px-10">
          <svg className="h-52 w-72" viewBox="0 0 320 220" fill="none" aria-hidden="true">
            <path d="M16 168h288" stroke="currentColor" strokeOpacity="0.35" strokeWidth="1.5" />
            <path d="M46 168V122h28v46" stroke="currentColor" strokeOpacity="0.45" strokeWidth="1.5" />
            <path d="M52 122 60 110l8 12" stroke="currentColor" strokeOpacity="0.45" strokeWidth="1.5" strokeLinejoin="round" />
            <path d="M236 168V108h36v60" stroke="currentColor" strokeOpacity="0.45" strokeWidth="1.5" />
            <path d="M244 108 254 94l10 14" stroke="currentColor" strokeOpacity="0.45" strokeWidth="1.5" strokeLinejoin="round" />
            <path d="M92 168V78l68-46 68 46v90" stroke="currentColor" strokeWidth="1.75" strokeLinejoin="round" />
            <path d="M148 168v-42h24v42" stroke="currentColor" strokeWidth="1.75" />
            <path d="M112 104h18v16h-18zM190 104h18v16h-18z" stroke="currentColor" strokeWidth="1.5" />
            <circle cx="160" cy="34" r="3" fill="currentColor" fillOpacity="0.8" />
          </svg>
          <p className="brand-word mt-8 text-3xl font-medium">TehranHouse</p>
          <span className="mt-5 h-px w-14 bg-sand/60" />
        </div>
      </section>

      <section dir="rtl" className="relative flex items-center justify-center overflow-hidden px-5 py-12">
        <div className="pointer-events-none absolute -right-16 top-10 h-56 w-56 rounded-full bg-white/80" />
        <div className="pointer-events-none absolute bottom-8 left-6 h-40 w-40 rounded-full bg-[#d7ebda]/80" />
        <form
          onSubmit={onSubmit}
          className="relative w-full max-w-md rounded-3xl border border-white/80 bg-white/55 p-7 shadow-[0_24px_60px_rgba(30,74,56,0.10)] backdrop-blur-2xl"
        >
          <h2 className="text-center text-2xl font-semibold">ورود به سامانه</h2>
          <div className="mt-6 flex rounded-full bg-white/50 p-1 text-sm">
            {loginModes.map(({ role, label }) => (
              <button
                key={role}
                type="button"
                aria-pressed={mode === role}
                disabled={busy !== null}
                className={`flex-1 rounded-full px-2 py-2 leading-5 ${mode === role ? "bg-pine text-white" : "text-ink/70"}`}
                onClick={() => switchMode(role)}
              >
                {label}
              </button>
            ))}
          </div>

          {officeSelection ? (
            <div className="mt-6 space-y-4">
              <label className="block text-sm">
                دفتر املاک
                <select
                  className="mt-2 w-full rounded-2xl border border-[#1e4a38]/30 bg-white px-4 py-3 outline-none focus:border-[#1f8a45]"
                  value={officeId}
                  onChange={(event) => {
                    setOfficeId(event.target.value);
                    setError("");
                  }}
                  disabled={busy !== null}
                  required
                >
                  <option value="" disabled>دفتر موردنظر را انتخاب کنید</option>
                  {officeSelection.offices.map((office) => <option key={office.id} value={office.id}>{office.name}</option>)}
                </select>
              </label>
              <button type="button" className="text-sm text-pine underline" disabled={busy !== null} onClick={resetChallenge}>
                بازگشت به ورود با شماره
              </button>
            </div>
          ) : challenge ? (
            <div className="mt-6 space-y-4">
              <p className="text-sm leading-7 text-ink/70">
                اگر شمارهٔ <bdi dir="ltr">{phone}</bdi> ثبت و فعال باشد، کد ورود به آن پیامک می‌شود.
              </p>
              <label className="block text-sm">
                کد تأیید ۶ رقمی
                <input
                  autoComplete="one-time-code"
                  className="mt-2 w-full rounded-2xl border border-[#1e4a38]/30 bg-white px-4 py-3 text-center tracking-widest outline-none focus:border-[#1f8a45]"
                  dir="ltr"
                  inputMode="numeric"
                  pattern="[0-9]{6}"
                  value={code}
                  onChange={(event) => {
                    setCode(normalizeCode(event.target.value));
                    setError("");
                  }}
                  readOnly={busy !== null}
                  required
                />
              </label>
              <p className="text-sm text-ink/70">
                {expiresIn > 0 ? `اعتبار کد: ${expiresIn} ثانیه` : "اعتبار کد به پایان رسیده است."}
              </p>
              <div className="flex flex-wrap justify-between gap-3 text-sm text-pine">
                <button type="button" className="underline" disabled={busy !== null} onClick={resetChallenge}>
                  تغییر شماره
                </button>
                <button
                  type="button"
                  className="underline disabled:text-ink/50 disabled:no-underline"
                  disabled={busy !== null || resendIn > 0}
                  onClick={sendCode}
                >
                  {resendIn > 0 ? `ارسال مجدد تا ${resendIn} ثانیه دیگر` : "ارسال مجدد کد"}
                </button>
              </div>
            </div>
          ) : needsOtp ? (
            <label className="mt-6 block text-sm">
              شماره موبایل
              <input
                className="mt-2 w-full rounded-2xl border border-[#1e4a38]/30 bg-white px-4 py-3 text-base shadow-[inset_0_1px_2px_rgba(30,74,56,0.06)] outline-none focus:border-[#1f8a45]"
                autoComplete="tel"
                inputMode="tel"
                type="tel"
                maxLength={32}
                placeholder="0912xxxxxxx"
                value={phone}
                onChange={(event) => setPhone(event.target.value)}
                readOnly={busy !== null}
                required
              />
            </label>
          ) : (
            <div className="mt-6 space-y-4">
              <label className="block text-sm">
                نام کاربری
                <input
                  className="mt-2 w-full rounded-2xl border border-[#1e4a38]/30 bg-white px-4 py-3 shadow-[inset_0_1px_2px_rgba(30,74,56,0.06)] outline-none focus:border-[#1f8a45]"
                  value={username}
                  autoComplete="username"
                  onChange={(event) => setUsername(event.target.value)}
                  required
                />
              </label>
              <label className="block text-sm">
                رمز عبور
                <input
                  type="password"
                  autoComplete="current-password"
                  className="mt-2 w-full rounded-2xl border border-[#1e4a38]/30 bg-white px-4 py-3 shadow-[inset_0_1px_2px_rgba(30,74,56,0.06)] outline-none focus:border-[#1f8a45]"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                />
              </label>
            </div>
          )}

          {error && <p role="alert" className="mt-4 rounded-2xl bg-red-50 px-4 py-3 text-sm leading-7 text-danger">{error}</p>}

          <button
            type="submit"
            disabled={busy !== null || (challenge !== null && (expiresIn === 0 || code.length !== 6)) || (officeSelection !== null && !officeId)}
            className="mt-6 w-full rounded-2xl border border-white/40 bg-[#1f8a45]/75 px-4 py-3 font-medium text-white shadow-[0_10px_28px_rgba(31,138,69,0.28),inset_0_1px_0_rgba(255,255,255,0.35)] backdrop-blur-xl disabled:opacity-60"
          >
            {busy === "send" ? "در حال ارسال کد..." : busy === "login" ? "در حال بررسی..." : actionLabel}
          </button>
          {needsOtp && (
            <p className="mt-4 text-sm leading-7 text-ink/60">
              {mode === "admin"
                ? "شماره‌ای را وارد کنید که سوپرادمین برای مدیریت دفتر ثبت کرده است."
                : "شماره‌ای را وارد کنید که مدیر دفتر ثبت و فعال کرده است."}
            </p>
          )}
        </form>
      </section>
    </main>
  );
}
