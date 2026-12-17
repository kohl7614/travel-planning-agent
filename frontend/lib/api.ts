import type { AuthResponse, Conversation, HistoryMessage, TravelItinerary, TripFormPayload } from './types';

const API_BASE_KEY = 'zhixing_api_base';
const DEFAULT_API_BASE = 'http://127.0.0.1:8000';

export function getApiBase(): string {
  try {
    return localStorage.getItem(API_BASE_KEY) || DEFAULT_API_BASE;
  } catch {
    return DEFAULT_API_BASE;
  }
}

export function setApiBase(base: string): void {
  try {
    localStorage.setItem(API_BASE_KEY, base);
  } catch {
  }
}

let accessToken = '';
export function setToken(token: string): void {
  accessToken = token;
}
export function getToken(): string {
  return accessToken;
}

let unauthorizedHandler: (() => void) | null = null;
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}
export function notifyUnauthorized(): void {
  unauthorizedHandler?.();
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  if (accessToken) {
    headers.set('Authorization', `Bearer ${accessToken}`);
  }

  let response: Response;
  try {
    response = await fetch(`${getApiBase()}${path}`, { ...options, headers });
  } catch {
    throw new ApiError(0, '网络连接异常');
  }

  if (response.status === 401) {
    unauthorizedHandler?.();
    throw new ApiError(401, '登录已过期，请重新登录');
  }

  if (!response.ok) {
    let detail = '请求失败';
    try {
      const body = (await response.json()) as { detail?: string; message?: string; msg?: string };
      detail = body.detail || body.message || body.msg || detail;
    } catch {
    }
    throw new ApiError(response.status, detail);
  }

  const body = (await response.json()) as unknown;
  if (body && typeof body === 'object' && 'code' in body && 'data' in body) {
    return (body as { data: T }).data;
  }
  return body as T;
}


export function registerApi(username: string, email: string, password: string): Promise<AuthResponse> {
  return request<AuthResponse>('/api/v1/users/register', {
    method: 'POST',
    body: JSON.stringify({ username, email, password }),
  });
}

export function loginApi(username: string, password: string): Promise<AuthResponse> {
  return request<AuthResponse>('/api/v1/users/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  });
}

export async function fetchConversationsApi(): Promise<Conversation[]> {
  const data = await request<Conversation[] | { conversations?: Conversation[] }>(
    '/api/v1/conversations',
  );
  return Array.isArray(data) ? data : data.conversations || [];
}

export function createConversationApi(): Promise<Conversation> {
  return request<Conversation>('/api/v1/conversations', {
    method: 'POST',
    body: JSON.stringify({ title: '新对话' }),
  });
}

export function fetchConversationApi(id: string): Promise<Conversation> {
  return request<Conversation>(`/api/v1/conversations/${id}`);
}

export async function fetchHistoryApi(id: string): Promise<HistoryMessage[]> {
  const data = await request<HistoryMessage[] | { messages?: HistoryMessage[] }>(
    `/api/v1/messages?conversation_id=${encodeURIComponent(id)}`,
  );
  return Array.isArray(data) ? data : data.messages || [];
}

function postStream(path: string, body: unknown): Promise<Response> {
  return new Promise<Response>((resolve, reject) => {
    fetch(`${getApiBase()}${path}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${accessToken}`,
      },
      body: JSON.stringify(body),
    })
      .then((res) => {
        if (res.status === 401) {
          unauthorizedHandler?.();
          reject(new ApiError(401, '登录已过期，请重新登录'));
          return;
        }
        resolve(res);
      })
      .catch(() => reject(new ApiError(0, '网络连接异常')));
  });
}

export function streamChatApi(
  conversationId: string,
  content: string,
  form?: TripFormPayload,
): Promise<Response> {
  return postStream(
    '/api/v1/messages',
    form ? { conversation_id: conversationId, content, form } : { conversation_id: conversationId, content },
  );
}

export async function fetchItineraryPlanApi(
  planId: string,
): Promise<TravelItinerary> {
  return request<TravelItinerary>(`/api/v1/itinerary-plans/${planId}`);
}

export interface CityOption {
  name: string;
  province: string;
}
export function fetchCitiesApi(q = ''): Promise<CityOption[]> {
  return request<CityOption[]>(
    `/api/v1/cities${q ? `?q=${encodeURIComponent(q)}` : ''}`,
  );
}

const SKILL_SUBMIT_PATHS: Record<string, string> = {
  train_multi_segment: '/api/v1/skills/train_multi_segment/submit',
  hotel_multi_segment: '/api/v1/skills/hotel_multi_segment/submit',
  flight_multi_segment: '/api/v1/skills/flight_multi_segment/submit',
  driving_multi_segment: '/api/v1/skills/driving_multi_segment/submit',
};

export function submitSkillApi(
  skillName: string,
  conversationId: string,
  payload: unknown,
): Promise<Response> {
  const path = SKILL_SUBMIT_PATHS[skillName];
  if (!path) throw new Error(`未登记的 UI Skill：${skillName}`);
  return postStream(path, { conversation_id: conversationId, payload });
}
