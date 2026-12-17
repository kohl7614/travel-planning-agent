
const HTML_ESCAPE_MAP: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};
const HTML_ESCAPE_REGEX = /[&<>"']/g;

export function escapeHtml(text: string): string {
  if (!text) return '';
  return (
    text
      .replace(HTML_ESCAPE_REGEX, (char) => HTML_ESCAPE_MAP[char])
      .replace(/\n/g, '<br>')
  );
}

const timeCache = new Map<string, string>();

export function formatTime(str?: string | null): string {
  if (!str) return '';
  const cached = timeCache.get(str);
  if (cached !== undefined) return cached;
  const d = new Date(str);
  if (Number.isNaN(d.getTime())) {
    timeCache.set(str, '');
    return '';
  }
  const result = `${d.getMonth() + 1}月${d.getDate()}日`;
  timeCache.set(str, result);
  return result;
}

export function throttle<T extends (...args: never[]) => void>(
  fn: T,
  wait = 100,
): (...args: Parameters<T>) => void {
  let timer: ReturnType<typeof setTimeout> | null = null;
  return (...args: Parameters<T>) => {
    if (timer) return;
    timer = setTimeout(() => {
      fn(...args);
      timer = null;
    }, wait);
  };
}

export function debounce<T extends (...args: never[]) => void>(
  fn: T,
  wait = 100,
): (...args: Parameters<T>) => void {
  let timer: ReturnType<typeof setTimeout> | null = null;
  return (...args: Parameters<T>) => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      fn(...args);
      timer = null;
    }, wait);
  };
}

export function cx(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(' ');
}
