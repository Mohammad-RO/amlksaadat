import { type FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, exportTelegramUsers, getTelegramUsers, sendTelegramUserMessage } from "../api";
import type { TelegramAudienceMessageResult, TelegramAudiencePage, TelegramAudienceUser } from "../types";

const number = new Intl.NumberFormat("fa-IR");
const MAX_MESSAGE_LENGTH = 4096;
const primaryButton = "rounded-full bg-pine px-4 py-2 text-sm text-white hover:bg-pine-dark disabled:opacity-50";
const secondaryButton = "rounded-full border border-panel-line px-4 py-2 text-sm text-pine hover:bg-panel-tint disabled:opacity-50";

function messageRequestId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

function TelegramMessageDialog({ user, botId, botUsername, close }: {
  user: TelegramAudienceUser;
  botId: string;
  botUsername: string | null;
  close: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const inFlight = useRef(false);
  const [text, setText] = useState("");
  const [requestId, setRequestId] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [receipt, setReceipt] = useState<TelegramAudienceMessageResult | null>(null);
  const [error, setError] = useState("");
  const [connectionLost, setConnectionLost] = useState(false);
  const textToSend = text.trim();

  useEffect(() => {
    const dialog = dialogRef.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  useEffect(() => {
    if (requestId) headingRef.current?.focus();
  }, [requestId]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!textToSend || inFlight.current) return;
    if (!requestId) {
      setRequestId(messageRequestId());
      return;
    }
    if (receipt && receipt.status !== "sending") return;
    inFlight.current = true;
    setSending(true);
    setError("");
    try {
      setReceipt(await sendTelegramUserMessage(user.telegram_user_id, botId, requestId, textToSend));
      setConnectionLost(false);
    } catch (err) {
      const uncertain = !(err instanceof ApiError) || err.status >= 500;
      setConnectionLost(uncertain);
      setError(uncertain
        ? "پاسخ سرور دریافت نشد. نتیجهٔ همین درخواست را دوباره بررسی کنید."
        : err.message);
    } finally {
      inFlight.current = false;
      setSending(false);
    }
  }

  function editMessage() {
    setRequestId(null);
    setReceipt(null);
    setError("");
  }

  const checking = receipt?.status === "sending" || connectionLost;
  const canEdit = requestId && !checking && receipt?.status !== "sent" && receipt?.status !== "unknown";
  const canSubmit = !receipt || receipt.status === "sending";

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="telegram-message-title"
      className="fixed inset-0 m-auto max-h-[85dvh] w-[calc(100%-2rem)] max-w-lg overflow-auto rounded-3xl bg-white p-5 text-ink shadow-xl backdrop:bg-black/40 sm:p-6"
      onCancel={(event) => {
        event.preventDefault();
        if (!inFlight.current) close();
      }}
    >
      <form onSubmit={submit} className="space-y-4">
        <div>
          <h3 ref={headingRef} id="telegram-message-title" tabIndex={-1} className="text-lg font-semibold text-pine">
            {requestId ? "پیش‌نمایش پیام" : "ارسال پیام"}
          </h3>
          <p className="mt-1 break-words text-sm text-ink/70">
            گیرنده <strong>{user.full_name || <bdi dir="ltr">{user.telegram_user_id}</bdi>}</strong>
            {botUsername && <> از طریق ربات <bdi dir="ltr">@{botUsername}</bdi></>}
          </p>
        </div>
        {requestId ? (
          <p dir="auto" className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-2xl bg-panel-tint p-4 text-sm leading-7">{textToSend}</p>
        ) : (
          <label className="block text-sm">
            متن پیام
            <textarea autoFocus value={text} onChange={(event) => setText(event.target.value)} dir="auto"
              maxLength={MAX_MESSAGE_LENGTH} rows={5}
              className="mt-2 block w-full resize-y rounded-xl border border-panel-line bg-panel-tint p-3 leading-7 outline-none focus:border-pine" />
            <span className="mt-1 block text-xs text-ink/60">{number.format(text.length)} از {number.format(MAX_MESSAGE_LENGTH)} نویسه</span>
          </label>
        )}
        {receipt?.status === "sent" && <p role="status" className="text-sm text-pine">تلگرام پیام را پذیرفت.</p>}
        {receipt?.status === "sending" && <p role="status" className="text-sm text-ink/70">ارسال این درخواست در حال بررسی است.</p>}
        {receipt?.detail && <p role="alert" className="text-sm text-danger">{receipt.detail}</p>}
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <div className="flex flex-wrap gap-2">
          {canEdit && <button type="button" className={secondaryButton} onClick={editMessage} disabled={sending}>ویرایش پیام</button>}
          {canSubmit && (
            <button key={requestId ? "confirm" : "preview"} type="submit" className={primaryButton} disabled={!textToSend || sending}>
              {sending ? "در حال بررسی…" : checking ? "بررسی نتیجه" : requestId ? "تأیید و ارسال" : "پیش‌نمایش"}
            </button>
          )}
          <button type="button" className={secondaryButton} onClick={close} disabled={sending}>
            {receipt || error ? "بستن" : "انصراف"}
          </button>
        </div>
      </form>
    </dialog>
  );
}

export function TelegramUsersSection() {
  const [data, setData] = useState<TelegramAudiencePage | null>(null);
  const [query, setQuery] = useState({ page: 1, generation: 0 });
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [exportError, setExportError] = useState("");
  const [selected, setSelected] = useState<TelegramAudienceUser | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getTelegramUsers(query.page, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setData(result);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) {
          setLoadError(err instanceof ApiError ? err.message : "خواندن فهرست کاربران انجام نشد.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [query]);

  function load(page: number) {
    setLoading(true);
    setLoadError("");
    setQuery((previous) => ({ page, generation: previous.generation + 1 }));
  }

  async function download() {
    setExporting(true);
    setExportError("");
    try {
      const blob = await exportTelegramUsers();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "telegram-users.xlsx";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setExportError(err instanceof ApiError ? err.message : "دریافت خروجی اکسل انجام نشد.");
    } finally {
      setExporting(false);
    }
  }

  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  return (
    <section className="mt-6 space-y-4 rounded-[28px] bg-white p-4 shadow-sm sm:p-5" aria-labelledby="telegram-users-title">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="telegram-users-title" className="text-lg font-semibold text-pine">کاربران بات تلگرام</h2>
          <p className="mt-1 text-sm text-ink/70">
            {data && !loadError && <>{number.format(data.total)} کاربر یکتا</>}
            {data?.bot_username && !loadError && <> · <bdi dir="ltr">@{data.bot_username}</bdi></>}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={secondaryButton} onClick={() => load(data?.page ?? 1)} disabled={loading}>تازه‌سازی</button>
          <button type="button" className={primaryButton} onClick={download} disabled={!data || loading || Boolean(loadError) || exporting}>
            {exporting ? "در حال آماده‌سازی…" : "خروجی اکسل"}
          </button>
        </div>
      </header>
      {exportError && <p className="text-sm text-danger" role="alert">{exportError}</p>}
      {loading ? <p role="status" className="text-sm text-ink/70">در حال خواندن فهرست کاربران…</p> : loadError ? (
        <p role="alert" className="text-sm text-danger">{loadError}</p>
      ) : data && (
        <>
          {!data.bot_enabled && <p className="text-sm text-ink/70">برای ارسال پیام، ربات این دفتر باید فعال باشد.</p>}
          {data.users.length === 0 ? <p className="rounded-2xl bg-panel-tint p-4 text-sm">کاربری برای این ربات ثبت نشده است.</p> : (
            <div className="overflow-x-auto rounded-2xl border border-panel-line">
              <table className="w-full text-right text-sm" aria-label="فهرست کاربران بات تلگرام">
                <thead className="bg-panel-tint text-pine">
                  <tr>{["نام", "نام کاربری", "شناسه تلگرام", "آخرین تعامل", "پیام"].map((label) => (
                    <th key={label} scope="col" className="whitespace-nowrap px-4 py-3 font-medium">{label}</th>
                  ))}</tr>
                </thead>
                <tbody>
                  {data.users.map((user) => (
                    <tr key={user.telegram_user_id} className="border-t border-panel-line">
                      <td className="min-w-28 break-words px-4 py-3" dir="auto">{user.full_name || "—"}</td>
                      <td className="px-4 py-3"><bdi dir="ltr">{user.username ? `@${user.username}` : "—"}</bdi></td>
                      <td className="whitespace-nowrap px-4 py-3"><bdi dir="ltr">{user.telegram_user_id}</bdi></td>
                      <td className="whitespace-nowrap px-4 py-3">{user.last_seen || "—"}</td>
                      <td className="whitespace-nowrap px-4 py-3">
                        {user.verified_for_bot ? (
                          <button type="button" className={secondaryButton} onClick={() => setSelected(user)} disabled={!data.bot_enabled}
                            aria-label={`پیام به ${user.full_name || user.telegram_user_id}`}>
                            ارسال پیام
                          </button>
                        ) : <span className="text-xs text-ink/70">منتظر تعامل با ربات</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {totalPages > 1 && (
            <nav aria-label="صفحه‌های کاربران" className="flex flex-wrap items-center justify-between gap-2">
              <button type="button" className={secondaryButton} disabled={data.page <= 1} onClick={() => load(data.page - 1)}>قبلی</button>
              <span className="text-sm text-ink/70">صفحهٔ {number.format(data.page)} از {number.format(totalPages)}</span>
              <button type="button" className={secondaryButton} disabled={data.page >= totalPages} onClick={() => load(data.page + 1)}>بعدی</button>
            </nav>
          )}
        </>
      )}
      {selected && data?.bot_id && (
        <TelegramMessageDialog user={selected} botId={data.bot_id} botUsername={data.bot_username} close={() => setSelected(null)} />
      )}
    </section>
  );
}
