import { combineReducers, configureStore } from '@reduxjs/toolkit';
import authReducer, {
  logoutThunk,
  rehydrateAuth,
} from './slices/authSlice';
import chatReducer, { rehydrateChat } from './slices/chatSlice';
import uiReducer, { showToast } from './slices/uiSlice';
import { setToken, setUnauthorizedHandler } from '@/lib/api';
import {
  loadPersistedAuth,
  loadPersistedChat,
  persistAuth,
  persistChat,
} from '@/lib/persist';

const rootReducer = combineReducers({
  auth: authReducer,
  chat: chatReducer,
  ui: uiReducer,
});

export const store = configureStore({
  reducer: rootReducer,
  devTools: process.env.NODE_ENV !== 'production',
  middleware: (getDefaultMiddleware) =>
    getDefaultMiddleware({
      serializableCheck: {
        ignoredActions: ['persist/PERSIST', 'persist/REHYDRATE'],
      },
    }),
});


const isClient = typeof window !== 'undefined';

if (isClient) {
  const auth = loadPersistedAuth();
  if (auth?.token) {
    store.dispatch(rehydrateAuth(auth));
  }
  const chat = loadPersistedChat();
  if (chat?.conversations.length) {
    store.dispatch(rehydrateChat(chat));
  }
}


store.subscribe(() => {
  const state = store.getState();
  setToken(state.auth.token);

  if (isClient) {
    persistAuth({ token: state.auth.token, user: state.auth.user });
    persistChat({
      conversations: state.chat.conversations,
      currentConversationId: state.chat.currentConversationId,
    });
  }
});

setUnauthorizedHandler(() => {
  store.dispatch(logoutThunk());
  store.dispatch(showToast({ message: '登录已过期，请重新登录', type: 'error' }));
});

export type RootState = ReturnType<typeof rootReducer>;
export type AppDispatch = typeof store.dispatch;
