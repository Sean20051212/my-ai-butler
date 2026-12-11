// Human-readable names for tools, and the one argument worth showing inline.

const LABELS: Record<string, string> = {
  files__list_allowed_folders: '查看授權資料夾',
  files__list_directory: '列出資料夾',
  files__read_text_file: '讀取檔案',
  files__search_files: '搜尋檔案',
  files__write_text_file: '寫入檔案',
  web__fetch_url: '讀取網頁',
  web__web_search: '搜尋網路',
  clock__now: '查看時間',
  memory__recall: '回想記憶',
  calendar__list_calendars: '查看日曆清單',
  calendar__list_events: '查看行程',
  calendar__search_events: '搜尋行程',
  calendar__get_event: '查看行程內容',
  calendar__suggest_time: '找空檔',
  calendar__create_event: '建立行程',
  calendar__update_event: '修改行程',
  calendar__respond_to_event: '回覆邀請',
  gmail__search_threads: '搜尋信件',
  gmail__get_thread: '讀取對話串',
  gmail__get_message: '讀取信件',
  gmail__list_drafts: '查看草稿',
  gmail__get_draft: '讀取草稿',
  gmail__create_draft: '寫草稿',
  gmail__update_draft: '修改草稿',
  gmail__list_labels: '查看標籤',
  gmail__trash_thread: '把對話串移到垃圾桶',
  gmail__trash_message: '把信移到垃圾桶',
};

export function toolLabel(name: string, server?: string | null, tool?: string): string {
  if (LABELS[name]) return LABELS[name];
  return server && tool ? `${server}：${tool}` : name;
}

/** The most telling argument (path, url, query…) for a one-line summary. */
export function toolHint(args: unknown): string {
  if (!args || typeof args !== 'object') return typeof args === 'string' ? args : '';
  const a = args as Record<string, unknown>;
  for (const key of ['path', 'url', 'query', 'pattern', 'folder', 'summary', 'subject']) {
    if (typeof a[key] === 'string' && a[key]) return a[key] as string;
  }
  return '';
}

export function prettyArgs(args: unknown): string {
  if (typeof args === 'string') return args;
  try {
    return JSON.stringify(args, null, 2);
  } catch {
    return String(args);
  }
}
