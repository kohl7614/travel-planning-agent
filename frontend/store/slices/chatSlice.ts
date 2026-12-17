import {
  createAsyncThunk,
  createSlice,
  type PayloadAction,
} from '@reduxjs/toolkit';
import {
  ApiError,
  createConversationApi,
  fetchConversationApi,
  fetchConversationsApi,
  fetchHistoryApi,
  fetchItineraryPlanApi,
  notifyUnauthorized,
  streamChatApi,
  submitSkillApi,
} from '@/lib/api';
import type {
  ChatMessage,
  Conversation,
  HistoryMessage,
  ItineraryPlanEvent,
  MessageRole,
  SendMessageArg,
  SkillEvent,
  SkillUiFrame,
  StreamEvent,
} from '@/lib/types';
import type { PersistedChat } from '@/lib/persist';
import { setPlanLoading, showToast, showPlan } from './uiSlice';
import type { RootState, AppDispatch } from '../index';


const createTypedAsyncThunk = createAsyncThunk.withTypes<{
  state: RootState;
  dispatch: AppDispatch;
}>();

export interface ChatState {
  conversations: Conversation[];
  currentConversationId: string | null;
  messages: ChatMessage[];
  isLoading: boolean;
  isStreaming: boolean;
  streamingMessageId: string | null;
  statusText: string | null;
  requirementSubmitted: boolean;
}

const initialState: ChatState = {
  conversations: [],
  currentConversationId: null,
  messages: [],
  isLoading: false,
  isStreaming: false,
  streamingMessageId: null,
  statusText: null,
  requirementSubmitted: false,
};


export const streamingTargets = new Map<string, HTMLDivElement>();

export const scrollContainerRef: { current: HTMLDivElement | null } = {
  current: null,
};

let pendingScroll = false;
export function requestScroll(): void {
  const container = scrollContainerRef.current;
  if (!container || pendingScroll) return;
  pendingScroll = true;
  requestAnimationFrame(() => {
    const el = scrollContainerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    pendingScroll = false;
  });
}

let msgSeq = 0;
function genId(prefix: string): string {
  msgSeq += 1;
  return `${prefix}-${Date.now()}-${msgSeq}`;
}

function waitForStreamTarget(id: string, timeoutMs = 5000): Promise<HTMLDivElement> {
  return new Promise((resolve, reject) => {
    const start = Date.now();
    const tick = () => {
      const el = streamingTargets.get(id);
      if (el) {
        resolve(el);
        return;
      }
      if (Date.now() - start > timeoutMs) {
        reject(new Error('stream target timeout'));
        return;
      }
      setTimeout(tick, 16);
    };
    tick();
  });
}

function appendChunkText(
  el: HTMLDivElement,
  text: string,
  textNodeRef: { node: Text },
): void {
  const parts = text.split('\n');
  for (let i = 0; i < parts.length; i += 1) {
    textNodeRef.node.textContent += parts[i];
    if (i < parts.length - 1) {
      el.appendChild(document.createElement('br'));
      textNodeRef.node = document.createTextNode('');
      el.appendChild(textNodeRef.node);
    }
  }
}

interface StreamAcc {
  fullText: string;
  errorText: string;
  planId?: string;
  planPending?: boolean;
  skillUi?: SkillUiFrame;
  waiting: boolean;
}

const WAIT_QUIET_MS = 900;

function handleStreamEvent(
  evt: StreamEvent,
  el: HTMLDivElement,
  textNodeRef: { node: Text },
  acc: StreamAcc,
  dispatch: AppDispatch,
  msgId: string,
): void {
  switch (evt.role) {
    case 'assistant': {
      const chunk = typeof evt.content === 'string' ? evt.content : '';
      if (chunk) {
        acc.fullText += chunk;
        appendChunkText(el, chunk, textNodeRef);
        requestScroll();
      }
      break;
    }
    case 'assistant_reset': {
      acc.fullText = '';
      el.textContent = '';
      textNodeRef.node = document.createTextNode('');
      el.appendChild(textNodeRef.node);
      break;
    }
    case 'skills': {
      const s = evt.content as SkillEvent | undefined;
      if (s?.title) dispatch(setStreamStatus(`${s.title}：${s.desc ?? ''}`));
      break;
    }
    case 'skill_ui': {
      const frame = evt.content as SkillUiFrame | undefined;
      if (frame?.skill_name) acc.skillUi = frame;
      break;
    }
    case 'itinerary_plans': {
      const c = evt.content as ItineraryPlanEvent | undefined;
      if (c?.status === 'success' && c.id) {
        acc.planId = c.id;
        dispatch(setStreamStatus(null));
      } else if (c?.status === 'pending') {
        acc.planPending = true;
        dispatch(setMsgPlanPending(msgId));
        dispatch(setStreamStatus(c.message || '行程清单生成中...'));
      } else if (c?.status === 'error') {
        acc.planPending = false;
        dispatch(setStreamStatus(null));
        dispatch(showToast({ message: c.message || '行程清单生成失败', type: 'error' }));
      }
      break;
    }
    case 'error': {
      acc.errorText =
        typeof evt.content === 'string' && evt.content ? evt.content : '服务异常，请稍后重试。';
      break;
    }
    case 'end': {
      if (evt.code === 401) notifyUnauthorized();
      break;
    }
    default:
      break;
  }
}

async function consumeStream(
  res: Response,
  msgId: string,
  dispatch: AppDispatch,
): Promise<StreamAcc> {
  const reader = res.body?.getReader();
  if (!reader) {
    const empty: StreamAcc = {
      fullText: '',
      errorText: '连接中断，请稍后重试。',
      waiting: false,
    };
    dispatch(commitStreamMessage({ id: msgId, content: empty.errorText }));
    return empty;
  }
  const decoder = new TextDecoder();
  const el = await waitForStreamTarget(msgId);
  const textNodeRef = { node: document.createTextNode('') };
  el.appendChild(textNodeRef.node);
  const acc: StreamAcc = { fullText: '', errorText: '', planPending: false, waiting: true };
  let buffer = '';

  let quietTimer: ReturnType<typeof setTimeout> | null = null;
  const armQuietTimer = () => {
    if (quietTimer) clearTimeout(quietTimer);
    quietTimer = setTimeout(() => {
      quietTimer = null;
      if (acc.waiting) return;
      acc.waiting = true;
      dispatch(setMsgWaiting({ id: msgId, waiting: true }));
    }, WAIT_QUIET_MS);
  };
  const stopQuietTimer = () => {
    if (quietTimer) {
      clearTimeout(quietTimer);
      quietTimer = null;
    }
  };

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith('data:')) continue;
      const data = trimmed.slice(5).trim();
      if (!data || data === '[DONE]') continue;
      try {
        const evt = JSON.parse(data) as StreamEvent;
        if (evt.role === 'assistant' && typeof evt.content === 'string' && evt.content) {
          if (acc.waiting) {
            acc.waiting = false;
            dispatch(setMsgWaiting({ id: msgId, waiting: false }));
          }
          armQuietTimer();
        }
        handleStreamEvent(evt, el, textNodeRef, acc, dispatch, msgId);
      } catch {
      }
    }
  }
  stopQuietTimer();

  el.textContent = '';
  dispatch(
    commitStreamMessage({
      id: msgId,
      content: acc.errorText || acc.fullText,
      planId: acc.planId,
      skillUi: acc.skillUi,
    }),
  );
  return acc;
}


export const fetchConversationsThunk = createTypedAsyncThunk(
  'chat/fetchConversations',
  async (_: void, { dispatch }) => {
    try {
      const convs = await fetchConversationsApi();
      dispatch(setConversations(convs));
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      dispatch(
        showToast({ message: e instanceof Error ? e.message : '获取行程失败', type: 'error' }),
      );
    }
  },
);

export const createConversationThunk = createTypedAsyncThunk(
  'chat/createConversation',
  async (_: void, { dispatch }) => {
    try {
      const conv = await createConversationApi();
      dispatch(setCurrentConversationId(conv.id));
      dispatch(clearMessages());
      dispatch(fetchConversationsThunk());
      dispatch(showToast({ message: '新行程已创建' }));
    } catch (e) {
      dispatch(showToast({ message: '创建失败', type: 'error' }));
    }
  },
);

export const switchConversationThunk = createTypedAsyncThunk(
  'chat/switchConversation',
  async (id: string, { getState, dispatch }) => {
    dispatch(setCurrentConversationId(id));

    try {
      const conv = await fetchConversationApi(id);
      if (getState().chat.currentConversationId !== id) return;
      dispatch(updateConversation(conv));
    } catch {
    }

    try {
      const msgs = await fetchHistoryApi(id);
      if (getState().chat.currentConversationId !== id) return;
      dispatch(
        setMessages(
          msgs.map((m: HistoryMessage) => ({
            id: genId('msg'),
            role: m.role,
            content:
              m.role === 'assistant'
                ? m.extra_info?.original || m.content
                : m.content,
            planId:
              m.extra_info?.itinerary_plans?.status === 'success' &&
              m.extra_info.itinerary_plans.id
                ? m.extra_info.itinerary_plans.id
                : undefined,
            skillUi:
              m.extra_info?.skill_ui?.skill_name
                ? m.extra_info.skill_ui
                : undefined,
            kind: 'normal' as const,
            createdAt: Date.now(),
          })),
        ),
      );
    } catch {
      if (getState().chat.currentConversationId !== id) return;
      dispatch(clearMessages());
    }
  },
);

export const sendMessageThunk = createTypedAsyncThunk(
  'chat/sendMessage',
  async (arg: string | SendMessageArg, { getState, dispatch }) => {
    const { content, form } = typeof arg === 'string' ? { content: arg, form: undefined } : arg;
    const trimmed = content.trim();
    const { auth, chat } = getState() as RootState;
    if (!trimmed || chat.isLoading) return;

    let conversationId = chat.currentConversationId;
    if (!conversationId) {
      await dispatch(createConversationThunk()).unwrap();
      conversationId = (getState() as RootState).chat.currentConversationId;
      if (!conversationId) return;
    }

    dispatch(setIsLoading(true));
    dispatch(
      appendMessage({
        id: genId('msg'),
        role: 'user',
        content: trimmed,
        kind: 'normal',
        createdAt: Date.now(),
      }),
    );
    const loadingId = genId('loading');
    dispatch(
      appendMessage({
        id: loadingId,
        role: 'assistant',
        content: '',
        kind: 'loading',
        createdAt: Date.now(),
      }),
    );

    try {
      const res = await streamChatApi(conversationId, trimmed, form);
      const isStream =
        res.ok && res.headers.get('content-type')?.includes('event-stream');

      if (!res.ok) {
        let detail = '请求失败';
        try {
          const body = (await res.json()) as { detail?: string; msg?: string };
          detail = body.detail || body.msg || detail;
        } catch {
        }
        throw new ApiError(res.status, detail);
      }

      if (isStream) {
        dispatch(removeMessage(loadingId));
        const msgId = genId('msg');
        dispatch(startStreaming(msgId));
        await consumeStream(res, msgId, dispatch);
      } else {
        dispatch(removeMessage(loadingId));
        try {
          const data = (await res.json()) as { content?: string; message?: string };
          dispatch(
            appendMessage({
              id: genId('msg'),
              role: 'assistant',
              content: data.content || data.message || JSON.stringify(data),
              kind: 'normal',
              createdAt: Date.now(),
            }),
          );
        } catch {
          dispatch(
            appendMessage({
              id: genId('msg'),
              role: 'assistant',
              content: '连接中断，请稍后重试。',
              kind: 'normal',
              createdAt: Date.now(),
            }),
          );
        }
      }
    } catch (e) {
      dispatch(removeMessage(loadingId));
      const fallback =
        e instanceof ApiError && e.status !== 0 ? e.detail : '连接中断，请稍后重试。';
      dispatch(
        appendMessage({
          id: genId('msg'),
          role: 'assistant',
          content: fallback,
          kind: 'normal',
          createdAt: Date.now(),
        }),
      );
    } finally {
      dispatch(setIsLoading(false));
      dispatch(endStreaming());
    }
  },
);

export const submitTrainSkillThunk = createTypedAsyncThunk(
  'chat/submitSkill',
  async (
    args: { skillName: string; payload: unknown },
    { getState, dispatch },
  ): Promise<{ ok: boolean; msg: string }> => {
    const conversationId = getState().chat.currentConversationId;
    if (!conversationId) return { ok: false, msg: '会话不存在，请刷新后重试' };
    dispatch(setIsLoading(true));
    try {
      const res = await submitSkillApi(args.skillName, conversationId, args.payload);
      if (!res.ok) {
        let detail = '提交失败，请重试';
        try {
          const body = (await res.json()) as { detail?: string; msg?: string };
          detail = body.detail || body.msg || detail;
        } catch {
        }
        return { ok: false, msg: detail };
      }
      const msgId = genId('msg');
      dispatch(startStreaming(msgId));
      const acc = await consumeStream(res, msgId, dispatch);
      return { ok: !acc.errorText, msg: acc.errorText };
    } catch (e) {
      return { ok: false, msg: e instanceof Error ? e.message : '提交失败，请重试' };
    } finally {
      dispatch(setIsLoading(false));
      dispatch(endStreaming());
    }
  },
);

export const fetchPlanThunk = createTypedAsyncThunk(
  'chat/fetchPlan',
  async (planId: string, { dispatch }) => {
    dispatch(setPlanLoading(true));
    try {
      const plan = await fetchItineraryPlanApi(planId);
      dispatch(showPlan(plan));
    } catch (e) {
      dispatch(
        showToast({
          message: e instanceof Error ? e.message : '行程清单加载失败',
          type: 'error',
        }),
      );
    } finally {
      dispatch(setPlanLoading(false));
    }
  },
);


const chatSlice = createSlice({
  name: 'chat',
  initialState,
  reducers: {
    resetChat() {
      return initialState;
    },
    setConversations(state, action: PayloadAction<Conversation[]>) {
      state.conversations = action.payload;
    },
    updateConversation(state, action: PayloadAction<Conversation>) {
      const conv = action.payload;
      const idx = state.conversations.findIndex((c) => c.id === conv.id);
      if (idx >= 0) state.conversations[idx] = conv;
      else state.conversations.unshift(conv);
    },
    setCurrentConversationId(state, action: PayloadAction<string | null>) {
      state.currentConversationId = action.payload;
      state.requirementSubmitted = action.payload !== null;
    },
    markRequirementSubmitted(state) {
      state.requirementSubmitted = true;
    },
    setMessages(state, action: PayloadAction<ChatMessage[]>) {
      state.messages = action.payload;
    },
    clearMessages(state) {
      state.messages = [];
      state.statusText = null;
    },
    appendMessage(state, action: PayloadAction<ChatMessage>) {
      state.messages.push(action.payload);
    },
    removeMessage(state, action: PayloadAction<string>) {
      state.messages = state.messages.filter((m) => m.id !== action.payload);
    },
    setIsLoading(state, action: PayloadAction<boolean>) {
      state.isLoading = action.payload;
    },
    setStreamStatus(state, action: PayloadAction<string | null>) {
      state.statusText = action.payload;
    },
    startStreaming(state, action: PayloadAction<string>) {
      state.isStreaming = true;
      state.streamingMessageId = action.payload;
      state.statusText = null;
      state.messages.push({
        id: action.payload,
        role: 'assistant',
        content: '',
        kind: 'normal',
        waiting: true,
        createdAt: Date.now(),
      });
    },
    setMsgWaiting(state, action: PayloadAction<{ id: string; waiting: boolean }>) {
      const msg = state.messages.find((m) => m.id === action.payload.id);
      if (msg) msg.waiting = action.payload.waiting;
    },
    commitStreamMessage(
      state,
      action: PayloadAction<{
        id: string;
        content: string;
        planId?: string;
        skillUi?: SkillUiFrame;
      }>,
    ) {
      const msg = state.messages.find((m) => m.id === action.payload.id);
      if (msg) {
        msg.content = action.payload.content;
        if (action.payload.planId) {
          msg.planId = action.payload.planId;
          msg.planPending = false;
        }
        if (action.payload.skillUi) {
          msg.skillUi = action.payload.skillUi;
          const skillName = action.payload.skillUi.skill_name;
          for (const m of state.messages) {
            if (m.id !== action.payload.id && m.skillUi?.skill_name === skillName) {
              delete m.skillUi;
            }
          }
        }
      }
      state.isStreaming = false;
      state.streamingMessageId = null;
      state.statusText = null;
    },
    endStreaming(state) {
      state.isStreaming = false;
      state.streamingMessageId = null;
      state.statusText = null;
    },
    setMsgPlanPending(state, action: PayloadAction<string>) {
      const msg = state.messages.find((m) => m.id === action.payload);
      if (msg) msg.planPending = true;
    },
    rehydrateChat(state, action: PayloadAction<PersistedChat>) {
      if (state.conversations.length === 0 && action.payload.conversations.length > 0) {
        state.conversations = action.payload.conversations;
        state.currentConversationId = action.payload.currentConversationId;
      }
    },
  },
});

export const {
  resetChat,
  setConversations,
  updateConversation,
  setCurrentConversationId,
  markRequirementSubmitted,
  setMessages,
  clearMessages,
  appendMessage,
  removeMessage,
  setIsLoading,
  setStreamStatus,
  startStreaming,
  setMsgWaiting,
  commitStreamMessage,
  endStreaming,
  setMsgPlanPending,
  rehydrateChat,
} = chatSlice.actions;
export default chatSlice.reducer;
