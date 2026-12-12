import { type FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, getTelegramFilters, saveTelegramFilters } from "../api";
import type { TelegramAreaRange, TelegramFilterOptions } from "../types";

type Field = keyof TelegramFilterOptions;
type MoneyField = "buy_prices" | "deposits" | "rents";
type DraftRow = { id: string; values: string[] };
type Draft = Record<Field, DraftRow[]>;
type Validation<T> = { value: T; error?: never } | { value?: never; error: string };

const BILLION = 1_000_000_000;
const MILLION = 1_000_000;
const MAX_ROWS = 50;
const moneyFields = {
  buy_prices: { unit: "میلیارد", factor: BILLION },
  deposits: { unit: "میلیارد", factor: BILLION },
  rents: { unit: "میلیون", factor: MILLION },
};
const labels = {
  buy_area: "متراژ خرید",
  rent_area: "متراژ اجاره",
  buy_prices: "حداکثر قیمت خرید",
  deposits: "حداکثر رهن",
  rents: "حداکثر اجارهٔ ماهانه",
};
const groups = {
  buy: ["buy_area", "buy_prices"],
  rent: ["rent_area", "deposits", "rents"],
} as const;

function isMoneyField(field: Field): field is MoneyField {
  return field in moneyFields;
}

function scaledText(value: number, factor: number) {
  const whole = Math.floor(value / factor);
  const rest = value % factor;
  if (!rest) return String(whole);
  const fraction = String(rest).padStart(String(factor).length - 1, "0").replace(/0+$/, "");
  return `${whole}.${fraction}`;
}

function readNumber(raw: string, factor: number, max: number): number | undefined {
  const text = raw.trim()
    .replace(/[۰-۹]/g, (digit) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(digit)))
    .replace(/[٠-٩]/g, (digit) => String("٠١٢٣٤٥٦٧٨٩".indexOf(digit)))
    .replace("٫", ".");
  if (!/^\d+(?:\.\d+)?$/.test(text)) return undefined;
  const [whole, fraction = ""] = text.split(".");
  const precision = String(factor).length - 1;
  if (fraction.length > precision) return undefined;
  const value = Number(whole) * factor + Number(fraction.padEnd(precision, "0"));
  return Number.isSafeInteger(value) && value > 0 && value <= max ? value : undefined;
}

function readRanges(rows: DraftRow[]): Validation<TelegramAreaRange[]> {
  const ranges: TelegramAreaRange[] = [];
  for (const { values } of rows) {
    const minimum = readNumber(values[0], 1, 1_000_000);
    const maximum = readNumber(values[1], 1, 1_000_000);
    if (minimum === undefined || maximum === undefined || minimum >= maximum) {
      return { error: "حداقل و حداکثر را با عدد صحیح مثبت وارد کنید. حداقل باید از حداکثر کمتر باشد." };
    }
    ranges.push({ minimum, maximum });
  }
  ranges.sort((a, b) => a.minimum - b.minimum || a.maximum - b.maximum);
  if (new Set(ranges.map(({ minimum, maximum }) => `${minimum}-${maximum}`)).size !== ranges.length) {
    return { error: "بازهٔ متراژ تکراری است." };
  }
  return { value: ranges };
}

function readAmounts(rows: DraftRow[], field: MoneyField): Validation<number[]> {
  const amounts: number[] = [];
  for (const { values } of rows) {
    const amount = readNumber(values[0], moneyFields[field].factor, 1_000_000_000_000_000);
    if (amount === undefined) return { error: "سقف مبلغ را به‌صورت عدد مثبت و بر اساس واحد همین بخش وارد کنید." };
    amounts.push(amount);
  }
  if (new Set(amounts).size !== amounts.length) return { error: "سقف مبلغ تکراری است." };
  return { value: amounts.sort((a, b) => a - b) };
}

function makeDraft(options: TelegramFilterOptions): Draft {
  function areaRows(field: "buy_area" | "rent_area") {
    return options[field].map(({ minimum, maximum }, index) => ({
      id: `${field}-${index}`, values: [String(minimum), String(maximum)],
    }));
  }
  function moneyRows(field: MoneyField) {
    return options[field].map((amount, index) => ({
      id: `${field}-${index}`, values: [scaledText(amount, moneyFields[field].factor)],
    }));
  }
  return {
    buy_area: areaRows("buy_area"),
    rent_area: areaRows("rent_area"),
    buy_prices: moneyRows("buy_prices"),
    deposits: moneyRows("deposits"),
    rents: moneyRows("rents"),
  };
}

function areaPreview(ranges: TelegramAreaRange[]) {
  return [...ranges.map(({ minimum, maximum }) => `${minimum} تا ${maximum} متر`),
    `${Math.max(...ranges.map((range) => range.maximum))} متر به بالا`, "مهم نیست"];
}

function moneyPreview(amounts: number[], field: MoneyField) {
  const { unit, factor } = moneyFields[field];
  const formatted = amounts.map((amount) => `${scaledText(amount, factor)} ${unit}`);
  const last = formatted[formatted.length - 1];
  const above = { buy_prices: `${last} به بالا`, deposits: `بالای ${last} تومان`, rents: `${last} تومان به بالا` }[field];
  const choices = formatted.map((value) => `${field === "buy_prices" ? "تا " : ""}${value} تومان`);
  return [...(field === "rents" ? ["بدون اجاره"] : []), ...choices, above, "مهم نیست"];
}

function FilterEditor({ field, rows, error, preview, edit, add, remove }: {
  field: Field;
  rows: DraftRow[];
  error?: string;
  preview?: string[];
  edit: (id: string, column: number, value: string) => void;
  add: () => void;
  remove: (id: string) => void;
}) {
  const unit = isMoneyField(field) ? `${moneyFields[field].unit} تومان` : "متر";
  const columns = isMoneyField(field) ? ["سقف مبلغ"] : ["حداقل", "حداکثر"];
  return (
    <fieldset className="min-w-0 rounded-2xl border border-panel-line p-3 sm:p-4">
      <legend className="px-2 text-sm font-semibold text-pine">{labels[field]} <span className="font-normal text-ink/60">({unit})</span></legend>
      <div className="space-y-2">
        {rows.map(({ id, values }, index) => (
          <div className="flex items-center gap-2" key={id}>
            {values.map((value, column) => (
              <input
                key={columns[column]}
                value={value}
                onChange={(event) => edit(id, column, event.target.value)}
                aria-label={`${columns[column]} ${labels[field]}، ردیف ${index + 1}، ${unit}`}
                placeholder={columns[column]}
                inputMode={isMoneyField(field) ? "decimal" : "numeric"}
                dir="ltr"
                maxLength={22}
                className="w-full min-w-0 rounded-xl border border-panel-line bg-panel-tint px-3 py-2 text-center outline-none focus:border-pine"
              />
            ))}
            <button type="button" onClick={() => remove(id)} disabled={rows.length === 1}
              aria-label={`حذف ردیف ${index + 1} ${labels[field]}`}
              className="shrink-0 rounded-xl px-2 py-2 text-sm text-danger disabled:opacity-40">
              حذف
            </button>
          </div>
        ))}
      </div>
      <button type="button" onClick={add} disabled={rows.length >= MAX_ROWS}
        className="mt-3 rounded-full border border-panel-line px-3 py-1.5 text-sm text-pine hover:bg-panel-tint disabled:opacity-40">
        افزودن گزینه
      </button>
      {error && <p className="mt-3 text-sm leading-6 text-danger">{error}</p>}
      {preview && (
        <details className="mt-3 rounded-xl bg-panel-tint p-3 text-sm">
          <summary className="cursor-pointer text-pine">پیش‌نمایش دکمه‌ها</summary>
          <ul className="mt-3 flex flex-wrap gap-2">
            {preview.map((label) => <li key={label} className="rounded-lg border border-panel-line bg-white px-2 py-1">{label}</li>)}
          </ul>
        </details>
      )}
    </fieldset>
  );
}

export function TelegramFiltersSection() {
  const [savedOptions, setSavedOptions] = useState<TelegramFilterOptions | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [revision, setRevision] = useState(0);
  const [scope, setScope] = useState<"buy" | "rent">("buy");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [conflict, setConflict] = useState(false);
  const nextRow = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    getTelegramFilters(controller.signal)
      .then(({ options, revision }) => {
        setSavedOptions(options);
        setDraft(makeDraft(options));
        setRevision(revision);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) {
          setError(err instanceof ApiError ? err.message : "خواندن تنظیمات بات انجام نشد.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [loadAttempt]);

  if (!draft || !savedOptions) {
    return (
      <section className="mt-6 rounded-[28px] bg-white p-5 text-sm shadow-sm">
        {loading ? <p role="status">در حال خواندن تنظیمات بات…</p> : (
          <>
            <p role="alert" className="text-danger">{error}</p>
            <button type="button" onClick={reload} className="mt-3 text-pine underline">تلاش دوباره</button>
          </>
        )}
      </section>
    );
  }

  const values = {
    buy_area: readRanges(draft.buy_area),
    rent_area: readRanges(draft.rent_area),
    buy_prices: readAmounts(draft.buy_prices, "buy_prices"),
    deposits: readAmounts(draft.deposits, "deposits"),
    rents: readAmounts(draft.rents, "rents"),
  };
  const options = values.buy_area.value && values.rent_area.value && values.buy_prices.value
    && values.deposits.value && values.rents.value ? {
      buy_area: values.buy_area.value, rent_area: values.rent_area.value,
      buy_prices: values.buy_prices.value, deposits: values.deposits.value, rents: values.rents.value,
    } : null;
  const changed = options !== null && JSON.stringify(options) !== JSON.stringify(savedOptions);
  const otherScope = scope === "buy" ? "rent" : "buy";
  const otherScopeInvalid = groups[otherScope].some((field) => Boolean(values[field].error));

  function reload() {
    setLoading(true);
    setError("");
    setSaved(false);
    setConflict(false);
    setDraft(null);
    setLoadAttempt((attempt) => attempt + 1);
  }

  function change(field: Field, update: (rows: DraftRow[]) => DraftRow[]) {
    setDraft((current) => current && { ...current, [field]: update(current[field]) });
    setSaved(false);
    if (!conflict) setError("");
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!options || !changed || saving || conflict) return;
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      const savedSettings = await saveTelegramFilters({ options, revision });
      setSavedOptions(savedSettings.options);
      setDraft(makeDraft(savedSettings.options));
      setRevision(savedSettings.revision);
      setSaved(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ذخیرهٔ تنظیمات بات انجام نشد.");
      setConflict(err instanceof ApiError && err.status === 409);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label="تنظیمات بات تلگرام" className="mt-6 space-y-4 rounded-[28px] bg-white p-4 shadow-sm sm:p-5">
      <div className="flex flex-wrap gap-2" aria-label="نوع معامله">
        {(["buy", "rent"] as const).map((group) => (
          <button type="button" key={group} aria-pressed={scope === group} onClick={() => setScope(group)}
            className={`rounded-full border border-panel-line px-4 py-2 text-sm ${scope === group ? "bg-pine text-white" : "bg-panel-tint text-pine"}`}>
            {group === "buy" ? "خرید" : "رهن و اجاره"}
          </button>
        ))}
      </div>
      <p className="text-sm leading-6 text-ink/70">عددها را بر اساس واحد هر بخش وارد کنید. گزینه‌های «به بالا» و «مهم نیست» خودکار ساخته می‌شوند.</p>
      <fieldset disabled={saving} className="grid min-w-0 gap-4 md:grid-cols-2 lg:grid-cols-[repeat(auto-fit,minmax(15rem,1fr))]">
        {groups[scope].map((field) => {
          const validation = values[field];
          const amounts = isMoneyField(field) ? values[field].value : undefined;
          const ranges = isMoneyField(field) ? undefined : values[field].value;
          const preview = amounts && isMoneyField(field) ? moneyPreview(amounts, field) : ranges && areaPreview(ranges);
          return (
            <FilterEditor key={field} field={field} rows={draft[field]} error={validation.error} preview={preview}
              edit={(id, column, value) => change(field, (rows) => rows.map((row) => row.id === id
                ? { ...row, values: row.values.map((previous, index) => index === column ? value : previous) }
                : row))}
              add={() => {
                const row = { id: `new-${nextRow.current++}`, values: isMoneyField(field) ? [""] : ["", ""] };
                change(field, (rows) => [...rows, row]);
              }}
              remove={(id) => change(field, (rows) => rows.filter((row) => row.id !== id))}
            />
          );
        })}
      </fieldset>
      {otherScopeInvalid && <p className="text-sm text-danger">گزینه‌های بخش {otherScope === "buy" ? "خرید" : "رهن و اجاره"} را بررسی کنید.</p>}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {saved && <p role="status" className="text-sm text-pine">تنظیمات بات ذخیره شد.</p>}
      <div className="flex flex-wrap items-center gap-3">
        <button type="submit" disabled={!changed || saving || conflict}
          className="rounded-full bg-pine px-5 py-2.5 text-sm text-white disabled:opacity-50">
          {saving ? "در حال ذخیره…" : "ذخیره تغییرات"}
        </button>
        {conflict && <button type="button" onClick={reload} className="text-sm text-pine underline">بارگذاری آخرین نسخه</button>}
      </div>
    </form>
  );
}
