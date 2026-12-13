import type { FactCategory, MemoryChange, Origin, Sensitivity } from './api';

export const CATEGORY_LABEL: Record<FactCategory, string> = {
  profile: '基本資料', preference: '偏好', plan: '計畫', event: '發生的事', knowledge: '資訊',
};

export const ACTION_LABEL: Record<MemoryChange['action'], string> = {
  added: '記住了', updated: '更新了', done: '完成', cancelled: '取消', reopened: '重新進行',
  invalidated: '不再成立', forgotten: '忘記了', linked: '關聯',
};

/** Badge text for a sensitivity level ('' = no badge). */
export const SENSITIVITY_LABEL: Record<Sensitivity, string> = {
  none: '', personal: '個資', sensitive: '敏感', high: '高敏感個資',
};

export const ORIGIN_LABEL: Record<Origin, string> = {
  user: '你說的', assistant: '助理整理', external: '外部內容',
};

/** Local date (YYYY-MM-DD) of an ISO timestamp; plain dates pass through. */
export function localDate(iso: string | null | undefined): string {
  if (!iso) return '';
  if (!iso.includes('T')) return iso;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}
