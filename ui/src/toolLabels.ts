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
};

export function toolLabel(name: string, server?: string | null, tool?: string): string {
  if (LABELS[name]) return LABELS[name];
  return server && tool ? `${server}：${tool}` : name;
}

/** The most telling argument (path, url, query…) for a one-line summary. */
export function toolHint(args: unknown): string {
  if (!args || typeof args !== 'object') return typeof args === 'string' ? args : '';
  const a = args as Record<string, unknown>;
  for (const key of ['path', 'url', 'query', 'pattern', 'folder']) {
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
