export type Role = "admin" | "agent";

export type OfficeChoice = { id: number; name: string };
export type Office = OfficeChoice & { admin_phones: string[]; description_template_enabled: boolean };
export type OfficeSelection = { selection_token: string; offices: OfficeChoice[] };

export type OfficeTelegramSettings = {
  enabled: boolean;
  name: string | null;
  username: string | null;
  status: "unconfigured" | "stopped" | "waiting" | "starting" | "running" | "error";
  last_error: string | null;
};

export type Session = {
  role: Role;
  name: string;
  office_name: string | null;
  description_template_enabled: boolean;
};

export type Agent = {
  id: number;
  name: string;
  phone: string;
  is_active: boolean;
  listings_count: number;
  created_at: string;
};

export type DivarColleague = {
  id: number;
  name: string;
  phone: string;
};

export type TelegramAreaRange = { minimum: number; maximum: number };

export type TelegramFilterOptions = {
  buy_area: TelegramAreaRange[];
  rent_area: TelegramAreaRange[];
  buy_prices: number[];
  deposits: number[];
  rents: number[];
};

export type TelegramFilterSettings = {
  options: TelegramFilterOptions;
  revision: number;
};

export type TelegramAudienceUser = {
  telegram_user_id: string;
  full_name: string | null;
  username: string | null;
  last_seen: string | null;
  verified_for_bot: boolean;
};

export type TelegramAudiencePage = {
  total: number;
  reachable_total: number;
  page: number;
  page_size: number;
  bot_id: string | null;
  bot_username: string | null;
  bot_enabled: boolean;
  users: TelegramAudienceUser[];
};

export type TelegramAudienceMessageResult = {
  status: "sending" | "sent" | "failed" | "unknown";
  detail: string | null;
};

export type TelegramBroadcast = {
  id: string;
  status: "queued" | "running" | "completed" | "stopped";
  total: number;
  sent: number;
  failed: number;
  unknown: number;
  detail: string | null;
};

export type DescriptionTemplateSettings = {
  llm_enabled: boolean;
  system_prompt: string;
};

export type DivarSyncChange = {
  label: string;
  old: string;
  new: string;
};

export type DivarSyncReport = {
  colleagues_added: string[];
  colleagues_removed: string[];
  colleague_phones: { name: string; old_phone: string; new_phone: string }[];
  colleague_renames: { old_name: string; new_name: string }[];
  ads_added: { title: string; consultant: string }[];
  ads_removed: { title: string; consultant: string }[];
  unchanged: number;
  consultant_changes: { title: string; old_name: string; new_name: string }[];
  spec_changes: { title: string; consultant: string; changes: DivarSyncChange[] }[];
  errors: { title: string; reason: string }[];
  deletions_applied: boolean;
  list_ready: boolean;
};

export type DivarColleagues = {
  url: string;
  posts_url: string;
  items: DivarColleague[];
  last_sync_at: string;
  last_sync_note: string;
  last_sync_report: DivarSyncReport | null;
};

export type DivarSync = {
  running: boolean;
  needs_login: boolean;
  colleagues_ready: boolean;
  total: number;
  completed: number;
  sent: number;
  skipped: number;
  removed: number;
  errors: string[];
  message: string;
  phase: string;
  current_index: number;
  current_title: string;
  current_author: string;
  paused: boolean;
};

export type DivarRefresh = {
  needs_login: boolean;
  added: number;
  removed: number;
  updated: number;
  url: string;
  items: DivarColleague[];
};

export type KashanoSettings = {
  url: string;
  username: string;
  password?: string;
  start_date: string;
  consultant_id: number | null;
};

export type KashanoReport = {
  added: number;
  updated: number;
  unchanged: number;
  removed: number;
  skipped: number;
  failed: number;
  image_warnings: number;
  llm_warnings: number;
  total: number;
  duration_seconds: number;
  complete: boolean;
  errors: string[];
  skipped_types: string[];
};

export type KashanoStatus = Omit<KashanoSettings, "password"> & {
  password_saved: boolean;
  phase: string;
  running: boolean;
  progress: number;
  total: number;
  active_count: number;
  message: string;
  last_sync_at: string | null;
  report: KashanoReport | null;
};

export type Listing = {
  id: number;
  title: string;
  divar_url: string;
  divar_token: string;
  area: number | null;
  price: number | null;
  bedrooms: number | null;
  category: string;
  deal_type: string;
  deposit: number | null;
  rent: number | null;
  deposit_min: number | null;
  deposit_max: number | null;
  rent_min: number | null;
  rent_max: number | null;
  rent_convertible: boolean;
  structured_text: string;
  unique_code: string;
  llm_used: boolean;
  searchable: boolean;
  image_count: number;
  archived: boolean;
  created_at_jalali: string;
  warnings: string[];
};
