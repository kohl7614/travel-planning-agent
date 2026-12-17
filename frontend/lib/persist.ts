import type { Conversation, User } from './types';

const isClient = typeof window !== 'undefined';

const AUTH_KEY = 'zhixing:auth';
const CHAT_KEY = 'zhixing:chat';

export interface PersistedAuth {
  token: string;
  user: User | null;
}

export interface PersistedChat {
  conversations: Conversation[];
  currentConversationId: string | null;
}

export function loadPersistedAuth(): PersistedAuth | null {
  if (!isClient) return null;
  try {
    const raw = localStorage.getItem(AUTH_KEY);
    return raw ? (JSON.parse(raw) as PersistedAuth) : null;
  } catch {
    return null;
  }
}

export function loadPersistedChat(): PersistedChat | null {
  if (!isClient) return null;
  try {
    const raw = localStorage.getItem(CHAT_KEY);
    return raw ? (JSON.parse(raw) as PersistedChat) : null;
  } catch {
    return null;
  }
}

export function persistAuth(data: PersistedAuth): void {
  if (!isClient) return;
  try {
    localStorage.setItem(AUTH_KEY, JSON.stringify(data));
  } catch {
  }
}

export function persistChat(data: PersistedChat): void {
  if (!isClient) return;
  try {
    localStorage.setItem(CHAT_KEY, JSON.stringify(data));
  } catch {
  }
}

export function clearPersistedState(): void {
  if (!isClient) return;
  try {
    localStorage.removeItem(AUTH_KEY);
    localStorage.removeItem(CHAT_KEY);
  } catch {
  }
}
