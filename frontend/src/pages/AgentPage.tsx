import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, clearToken, createListing, deleteListing, myListings } from "../api";
import type { Listing } from "../types";

const money = new Intl.NumberFormat("fa-IR");

function field(value: number | null, suffix: string) {
  if (value === null) return "نامشخص";
  return `${money.format(value)} ${suffix}`;
}

function moneyRange(low: number | null, high: number | null, highFirst = false) {
  if (low === null && high === null) return "نامشخص";
  if (low === null) return `${money.format(high as number)} تومان`;
  if (high === null || low === high) return `${money.format(low)} تومان`;
  const first = highFirst ? high : low;
  const second = highFirst ? low : high;
  return `از ${money.format(first)} تا ${money.format(second)} تومان`;
}

export function AgentPage({ name, officeName }: { name: string; officeName: string | null }) {
  const navigate = useNavigate();
  const [url, setUrl] = useState("");
  const [items, setItems] = useState<Listing[]>([]);
  const [error, setError] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [pendingId, setPendingId] = useState<number | null>(null);
  const [openIds, setOpenIds] = useState<number[]>([]);

  function toggle(id: number) {
    setOpenIds((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  }

  async function load() {
    const rows = await myListings();
    setItems(rows);
  }

  useEffect(() => {
    load().catch((err: unknown) => {
      setError(err instanceof ApiError ? err.message : "فهرست آگهی‌ها خوانده نشد.");
    });
  }, []);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setWarnings([]);
    try {
      const created = await createListing(url.trim());
      setWarnings(created.warnings);
      setUrl("");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ثبت آگهی انجام نشد.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: number) {
    setError("");
    try {
      await deleteListing(id);
      setPendingId(null);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "حذف انجام نشد.");
    }
  }

  return (
    <main className="app-scene min-h-dvh px-4 py-5 sm:py-8">
      <header dir="rtl" className="mx-auto flex max-w-5xl items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <p className="text-sm text-moss">پنل مشاور</p>
          <h1 className="text-xl font-semibold text-pine sm:text-2xl">{name || "مشاور"}</h1>
        </div>
        <div className="flex min-w-0 max-w-[50%] flex-col items-end gap-2">
          {officeName && <p className="wrap-break-word text-left text-sm font-semibold text-pine">{officeName}</p>}
          <button
            className="rounded-full border border-panel-line bg-white px-4 py-2 text-sm text-pine shadow-sm hover:bg-panel-tint"
            onClick={() => {
              clearToken();
              navigate("/");
            }}
          >
            خروج
          </button>
        </div>
      </header>

      <form onSubmit={onSubmit} className="mx-auto mt-6 max-w-5xl rounded-3xl border border-panel-line bg-white p-4 shadow-sm sm:mt-8 sm:p-5">
        <label className="block text-sm font-medium">
          لینک آگهی دیوار
          <input
            className="mt-2 w-full rounded-2xl border border-panel-line bg-panel-tint px-4 py-3 outline-none focus:border-pine"
            placeholder="https://divar.ir/v/..."
            dir="ltr"
            inputMode="url"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            required
          />
        </label>
        <button
          type="submit"
          disabled={busy}
          className="mt-4 w-full rounded-full bg-pine px-5 py-3 text-sm text-white hover:bg-pine-dark disabled:opacity-60 sm:w-auto"
        >
          {busy ? "در حال خواندن دیوار..." : "ثبت آگهی"}
        </button>
        {error && <p className="mt-4 rounded-2xl bg-red-50 px-4 py-3 text-sm leading-7 text-danger">{error}</p>}
        {warnings.length > 0 && (
          <ul className="mt-4 space-y-2 rounded-2xl bg-amber-50 px-4 py-3 text-sm leading-7 text-copper">
            {warnings.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        )}
      </form>

      <section className="mx-auto mt-8 max-w-5xl">
        <h2 className="text-lg font-semibold text-pine">آگهی‌های من</h2>
        {items.length === 0 ? (
          <p className="mt-4 rounded-3xl border border-dashed border-panel-line bg-white px-5 py-8 text-sm text-ink/70">
            هنوز آگهی‌ای ثبت نشده است.
          </p>
        ) : (
          <div className="mt-4 space-y-3">
            {items.map((item) => {
              const open = openIds.includes(item.id);
              return (
                <article key={item.id} className="overflow-hidden rounded-3xl border border-panel-line bg-white shadow-sm">
                  <button
                    type="button"
                    className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2 px-4 py-4 text-right hover:bg-panel-tint sm:flex sm:gap-3 sm:px-5"
                    aria-expanded={open}
                    onClick={() => toggle(item.id)}
                  >
                    <h3 className="min-w-0 flex-1 font-semibold leading-7">{item.title}</h3>
                    <span className="col-start-1 row-start-2 flex flex-wrap items-center gap-2 sm:shrink-0 sm:justify-end">
                      {item.deal_type && (
                        <span className="rounded-full bg-panel-tint px-3 py-1 text-xs text-pine">{item.deal_type}</span>
                      )}
                      {item.category && (
                        <span className="rounded-full bg-panel-tint px-3 py-1 text-xs text-pine">{item.category}</span>
                      )}
                    </span>
                    <svg
                      viewBox="0 0 20 20"
                      aria-hidden="true"
                      className={`col-start-2 row-span-2 row-start-1 h-5 w-5 shrink-0 text-moss transition-transform ${open ? "rotate-180" : ""}`}
                    >
                      <path
                        d="M5 7.5 10 12.5 15 7.5"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </button>
                  {open && (
                    <div className="border-t border-panel-line px-4 py-4 sm:px-5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <p className="text-sm text-ink/60">{item.created_at_jalali}</p>
                        <span className="rounded-full bg-panel-tint px-3 py-1 text-sm text-pine">کد {item.unique_code}</span>
                      </div>
                      <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-3">
                        <div className="rounded-2xl bg-panel-tint px-3 py-2">متراژ: {field(item.area, "متر")}</div>
                        {item.deal_type === "اجاره" ? (
                          <>
                            <div className="rounded-2xl bg-panel-tint px-3 py-2">
                              رهن: {moneyRange(item.deposit_min ?? item.deposit, item.deposit_max ?? item.deposit)}
                            </div>
                            <div className="rounded-2xl bg-panel-tint px-3 py-2">
                              اجاره: {moneyRange(item.rent_min ?? item.rent, item.rent_max ?? item.rent, true)}
                            </div>
                            {item.rent_convertible && (
                              <div className="rounded-2xl bg-panel-tint px-3 py-2">ودیعه و اجاره: قابل تبدیل</div>
                            )}
                          </>
                        ) : (
                          <div className="rounded-2xl bg-panel-tint px-3 py-2">
                            قیمت: {item.price === null ? "نامشخص" : `${money.format(item.price)} تومان`}
                          </div>
                        )}
                        <div className="rounded-2xl bg-panel-tint px-3 py-2">خواب: {item.bedrooms ?? "نامشخص"}</div>
                      </dl>
                      <pre className="mt-4 whitespace-pre-wrap wrap-anywhere rounded-2xl bg-panel-tint px-4 py-3 font-sans text-sm leading-7">
                        {item.structured_text}
                      </pre>
                      <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
                        <a className="touch-link text-pine underline" href={item.divar_url} target="_blank" rel="noreferrer">
                          لینک دیوار
                        </a>
                        <span className="text-ink/50">{item.image_count} عکس</span>
                        {!item.searchable && <span className="text-danger">خارج از جستجوی ربات</span>}
                        {pendingId === item.id ? (
                          <>
                            <button className="text-danger" onClick={() => remove(item.id)}>
                              تأیید حذف
                            </button>
                            <button onClick={() => setPendingId(null)}>انصراف</button>
                          </>
                        ) : (
                          <button className="text-danger" onClick={() => setPendingId(item.id)}>
                            حذف
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>
    </main>
  );
}
