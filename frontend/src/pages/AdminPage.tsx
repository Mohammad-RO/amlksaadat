import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, clearToken, createAgent, listAgents, systemHealth, updateAgent } from "../api";
import type { Agent } from "../types";
import { HouseIcon, LogoMark, LogoutIcon, MegaphoneIcon, PencilIcon, UserIcon } from "../icons";
import { mobileFormatError, normalizeRegisteredMobile } from "../mobile";
import { DescriptionTemplateSection } from "./DescriptionTemplateSection";
import { DivarColleaguesSection } from "./DivarColleaguesSection";
import { KashanoSection } from "./KashanoSection";
import { TelegramFiltersSection } from "./TelegramFiltersSection";
import { TelegramUsersSection } from "./TelegramUsersSection";

const emptyEdit = { id: 0, name: "", phone: "" };

export function AdminPage({ officeName, descriptionTemplateEnabled }: { officeName: string; descriptionTemplateEnabled: boolean }) {
  const navigate = useNavigate();
  const [tab, setTab] = useState<"agents" | "divar" | "kashano" | "description" | "telegram" | "telegram-users">("divar");
  const [agents, setAgents] = useState<Agent[]>([]);
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [edit, setEdit] = useState(emptyEdit);
  const [archiveReady, setArchiveReady] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const selectedTab = tab === "description" && !descriptionTemplateEnabled ? "divar" : tab;

  async function refresh() {
    setAgents(await listAgents());
  }

  useEffect(() => {
    refresh().catch((err: unknown) => setError(err instanceof ApiError ? err.message : "فهرست مشاوران خوانده نشد."));
    systemHealth()
      .then((health) => setArchiveReady(health.archive_configured))
      .catch(() => setArchiveReady(false));
  }, []);

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    const mobile = normalizeRegisteredMobile(phone);
    if (!mobile) {
      setError(mobileFormatError);
      return;
    }
    setBusy(true);
    setError("");
    try {
      await createAgent(name.trim(), mobile);
      setName("");
      setPhone("");
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ثبت مشاور انجام نشد.");
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit(event: FormEvent) {
    event.preventDefault();
    const mobile = normalizeRegisteredMobile(edit.phone);
    if (!mobile) {
      setError(mobileFormatError);
      return;
    }
    setError("");
    try {
      await updateAgent(edit.id, { name: edit.name.trim(), phone: mobile });
      setEdit(emptyEdit);
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ویرایش انجام نشد.");
    }
  }

  async function toggle(agent: Agent) {
    setError("");
    try {
      await updateAgent(agent.id, { is_active: !agent.is_active });
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "تغییر وضعیت انجام نشد.");
    }
  }

  return (
    <main className="app-scene relative min-h-dvh overflow-hidden">
      <div className="pointer-events-none absolute inset-0" aria-hidden="true">
        <svg className="scene-house absolute -right-6 top-16 h-40 w-52" viewBox="0 0 200 150" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M18 78 100 22l82 56v58H18V78z" />
          <path d="M78 136V96h28v40" />
          <path d="M42 92h22v18H42zM136 92h22v18h-22z" />
        </svg>
        <svg className="scene-house absolute bottom-8 left-6 h-36 w-48" viewBox="0 0 200 150" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M24 84 100 28l76 56v52H24V84z" />
          <path d="M86 136V100h24v36" />
        </svg>
      </div>
      <div className="relative mx-auto min-h-dvh max-w-5xl px-4 py-5 sm:py-8">
      <header className="flex flex-col gap-4 sm:flex-row sm:flex-wrap sm:items-start sm:justify-between">
        <div className="flex min-w-0 items-center gap-3">
          <LogoMark className="h-10 w-10 shrink-0 sm:h-14 sm:w-14" />
          <p className="text-sm text-ink/55">مدیریت هوشمند املاک، سریع‌تر، آسان‌تر</p>
        </div>
        <div className="flex min-w-0 items-center justify-between gap-3">
          <h1 className="flex min-w-0 items-center gap-2 text-sm font-medium text-ink/75">
            <UserIcon className="h-5 w-5 shrink-0 text-[#1f8a45]" />
            <span>مدیریت {officeName}</span>
          </h1>
          <button
            className="flex shrink-0 items-center gap-2 rounded-full border border-[#d5e6d6] bg-white px-4 py-2 text-sm text-[#1f8a45] shadow-sm"
            onClick={() => {
              clearToken();
              navigate("/");
            }}
          >
            <LogoutIcon className="h-4 w-4" />
            خروج
          </button>
        </div>
      </header>

      {!archiveReady && (
        <p className="mt-6 rounded-2xl bg-amber-50 px-4 py-3 text-sm leading-7 text-copper">
          کانال آرشیو تلگرام هنوز تنظیم نشده است. تا وقتی شناسه کانال خصوصی در env نباشد، عکس‌ها فقط با آدرس دیوار نگه داشته می‌شوند.
        </p>
      )}

      <nav aria-label="بخش‌های مدیریت دفتر" className="mt-6 grid gap-2 sm:flex sm:flex-wrap">
        <button
          className={`flex items-center gap-2 rounded-full px-5 py-2.5 text-sm ${selectedTab === "divar" ? "bg-[#1f8a45] text-white shadow-sm" : "border border-[#d5e6d6] bg-white text-[#1f8a45]"}`}
          onClick={() => setTab("divar")}
          aria-current={selectedTab === "divar" ? "page" : undefined}
        >
          <HouseIcon className="h-4 w-4" />
          همکاران پنل دیوار
        </button>
        <button
          className={`flex items-center gap-2 rounded-full px-5 py-2.5 text-sm ${selectedTab === "kashano" ? "bg-[#1f8a45] text-white shadow-sm" : "border border-[#d5e6d6] bg-white text-[#1f8a45]"}`}
          onClick={() => setTab("kashano")}
          aria-current={selectedTab === "kashano" ? "page" : undefined}
        >
          <HouseIcon className="h-4 w-4" />
          آگهی‌های کاشانو
        </button>
        {descriptionTemplateEnabled && (
          <button
            className={`flex items-center gap-2 rounded-full px-5 py-2.5 text-sm ${selectedTab === "description" ? "bg-[#1f8a45] text-white shadow-sm" : "border border-[#d5e6d6] bg-white text-[#1f8a45]"}`}
            onClick={() => setTab("description")}
            aria-current={selectedTab === "description" ? "page" : undefined}
          >
            <PencilIcon className="h-4 w-4" />
            تنظیم قالب توضیحات
          </button>
        )}
        <button
          className={`flex items-center gap-2 rounded-full px-5 py-2.5 text-sm ${selectedTab === "agents" ? "bg-[#1f8a45] text-white shadow-sm" : "border border-[#d5e6d6] bg-white text-[#1f8a45]"}`}
          onClick={() => setTab("agents")}
          aria-current={selectedTab === "agents" ? "page" : undefined}
        >
          <UserIcon className="h-4 w-4" />
          مشاوران خارج از پنل دیوار
        </button>
        <button
          className={`flex items-center gap-2 rounded-full px-5 py-2.5 text-sm ${selectedTab === "telegram" ? "bg-[#1f8a45] text-white shadow-sm" : "border border-[#d5e6d6] bg-white text-[#1f8a45]"}`}
          onClick={() => setTab("telegram")}
          aria-current={selectedTab === "telegram" ? "page" : undefined}
        >
          <MegaphoneIcon className="h-4 w-4" />
          تنظیمات بات تلگرام
        </button>
        <button
          className={`flex items-center gap-2 rounded-full px-5 py-2.5 text-sm ${selectedTab === "telegram-users" ? "bg-[#1f8a45] text-white shadow-sm" : "border border-[#d5e6d6] bg-white text-[#1f8a45]"}`}
          onClick={() => setTab("telegram-users")}
          aria-current={selectedTab === "telegram-users" ? "page" : undefined}
        >
          <UserIcon className="h-4 w-4" />
          کاربران بات تلگرام
        </button>
      </nav>
      {error && <p role="alert" className="mt-4 rounded-2xl bg-red-50 px-4 py-3 text-sm leading-7 text-danger">{error}</p>}

      {selectedTab === "divar" ? (
        <DivarColleaguesSection />
      ) : selectedTab === "kashano" ? (
        <KashanoSection agents={agents} />
      ) : selectedTab === "description" ? (
        <DescriptionTemplateSection />
      ) : selectedTab === "telegram" ? (
        <TelegramFiltersSection />
      ) : selectedTab === "telegram-users" ? (
        <TelegramUsersSection />
      ) : (
        <>
          <form onSubmit={onCreate} className="mt-6 grid gap-3 rounded-[28px] border border-panel-line bg-white p-4 shadow-[0_10px_30px_rgba(40,90,50,0.06)] sm:grid-cols-2 sm:p-5 lg:grid-cols-[1fr_1fr_auto]">
            <input
              className="rounded-2xl border border-panel-line bg-panel-tint px-4 py-3 outline-none focus:border-pine"
              placeholder="نام مشاور"
              aria-label="نام مشاور"
              value={name}
              onChange={(event) => setName(event.target.value)}
              required
            />
            <input
              className="rounded-2xl border border-panel-line bg-panel-tint px-4 py-3 outline-none focus:border-pine"
              placeholder="شماره موبایل"
              aria-label="شماره موبایل مشاور"
              type="tel"
              autoComplete="off"
              dir="ltr"
              maxLength={32}
              value={phone}
              onChange={(event) => setPhone(event.target.value)}
              required
            />
            <button disabled={busy} className="rounded-full bg-pine px-5 py-3 text-white hover:bg-pine-dark disabled:opacity-60">
              افزودن
            </button>
          </form>

          <div className="mt-5 sm:overflow-hidden sm:rounded-[28px] sm:border sm:border-panel-line sm:bg-white sm:shadow-[0_10px_30px_rgba(40,90,50,0.06)]">
            <table role="table" aria-label="مشاوران خارج از پنل دیوار" className="agent-table w-full text-sm">
              <thead className="bg-panel-tint text-pine">
                <tr>
                  <th scope="col" className="px-4 py-3 text-right font-medium">نام</th>
                  <th scope="col" className="px-4 py-3 text-right font-medium">شماره</th>
                  <th scope="col" className="px-4 py-3 text-right font-medium">فایل</th>
                  <th scope="col" className="px-4 py-3 text-right font-medium">وضعیت</th>
                  <th scope="col" className="px-4 py-3 text-right font-medium">عملیات</th>
                </tr>
              </thead>
              <tbody role="rowgroup">
                {agents.map((agent) => (
                  <tr role="row" key={agent.id} className="border-t border-panel-line">
                    <td role="cell" className="agent-name px-4 py-3">{agent.name}</td>
                    <td role="cell" className="agent-phone px-4 py-3"><bdi dir="ltr">{agent.phone}</bdi></td>
                    <td role="cell" className="agent-count px-4 py-3">
                      <span>{agent.listings_count}</span>
                      <span aria-hidden="true" className="text-xs sm:hidden">فایل</span>
                    </td>
                    <td role="cell" className="agent-status px-4 py-3">
                      <span className={agent.is_active ? "text-pine" : "text-ink/60"}>{agent.is_active ? "فعال" : "غیرفعال"}</span>
                    </td>
                    <td role="cell" className="agent-actions px-4 py-3">
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                        <button className="text-pine" onClick={() => setEdit({ id: agent.id, name: agent.name, phone: agent.phone })}>
                          ویرایش
                        </button>
                        <button className="text-moss" onClick={() => toggle(agent)}>
                          {agent.is_active ? "غیرفعال‌سازی" : "فعال‌سازی"}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
                {agents.length === 0 && (
                  <tr role="row">
                    <td role="cell" className="agent-empty px-4 py-8 text-ink/50" colSpan={5}>
                      هنوز مشاوری ثبت نشده است.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {edit.id > 0 && (
            <form onSubmit={saveEdit} className="mt-4 grid gap-3 rounded-[28px] border border-panel-line bg-white p-4 shadow-[0_10px_30px_rgba(40,90,50,0.06)] sm:grid-cols-2 sm:p-5 lg:grid-cols-[1fr_1fr_auto_auto]">
              <input aria-label="نام مشاور" className="rounded-2xl border border-panel-line bg-panel-tint px-4 py-3 outline-none focus:border-pine" value={edit.name} onChange={(event) => setEdit({ ...edit, name: event.target.value })} required />
              <input
                className="rounded-2xl border border-panel-line bg-panel-tint px-4 py-3 outline-none focus:border-pine"
                aria-label="شماره موبایل مشاور"
                type="tel"
                autoComplete="off"
                dir="ltr"
                maxLength={32}
                value={edit.phone}
                onChange={(event) => setEdit({ ...edit, phone: event.target.value })}
                required
              />
              <button className="rounded-full bg-pine px-4 py-3 text-white hover:bg-pine-dark">ذخیره</button>
              <button type="button" className="rounded-full border border-panel-line bg-white px-4 py-3 text-pine" onClick={() => setEdit(emptyEdit)}>
                بستن
              </button>
            </form>
          )}
        </>
      )}
      </div>
    </main>
  );
}
