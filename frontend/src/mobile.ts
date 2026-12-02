export const mobileFormatError = "شماره موبایل ایران را مانند 09121234567 وارد کنید.";

export function normalizeRegisteredMobile(raw: string): string | null {
  const value = raw
    .trim()
    .replace(/[۰-۹]/g, (digit) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(digit)))
    .replace(/[٠-٩]/g, (digit) => String("٠١٢٣٤٥٦٧٨٩".indexOf(digit)));
  if (!/^\+?[0-9]+(?:[ \t\u00a0\u202f-]+[0-9]+)*$/.test(value)) return null;

  const compact = value.replace(/[ \t\u00a0\u202f-]/g, "");
  const match = /^(?:0|(?:\+|00)?98)?(9[0-9]{9})$/.exec(compact);
  return match ? `0${match[1]}` : null;
}
