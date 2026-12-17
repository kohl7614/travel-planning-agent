import { createAsyncThunk, createSlice, type PayloadAction } from '@reduxjs/toolkit';
import { loginApi, registerApi, setToken } from '@/lib/api';
import { clearPersistedState, type PersistedAuth } from '@/lib/persist';
import type { User } from '@/lib/types';
import { resetChat } from './chatSlice';

export interface AuthState {
  token: string;
  user: User | null;
  submitting: boolean;
}

const initialState: AuthState = {
  token: '',
  user: null,
  submitting: false,
};


export const loginThunk = createAsyncThunk(
  'auth/login',
  async ({ username, password }: { username: string; password: string }) => {
    return await loginApi(username, password);
  },
);

export const registerThunk = createAsyncThunk(
  'auth/register',
  async ({ username, email, password }: { username: string; email: string; password: string }) => {
    return await registerApi(username, email, password);
  },
);

export const logoutThunk = createAsyncThunk('auth/logout', async (_, { dispatch }) => {
  clearPersistedState();
  setToken('');
  dispatch(authLogout());
  dispatch(resetChat());
});


const authSlice = createSlice({
  name: 'auth',
  initialState,
  reducers: {
    authLogout(state) {
      state.token = '';
      state.user = null;
      state.submitting = false;
    },
    rehydrateAuth(state, action: PayloadAction<PersistedAuth>) {
      if (!state.token && action.payload.token) {
        state.token = action.payload.token;
        state.user = action.payload.user;
      }
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(loginThunk.pending, (state) => {
        state.submitting = true;
      })
      .addCase(registerThunk.pending, (state) => {
        state.submitting = true;
      })
      .addCase(loginThunk.fulfilled, (state, action) => {
        state.token = action.payload.access_token;
        state.user = action.payload.user;
        state.submitting = false;
        setToken(action.payload.access_token);
      })
      .addCase(loginThunk.rejected, (state) => {
        state.submitting = false;
      })
      .addCase(registerThunk.fulfilled, (state, action) => {
        state.token = action.payload.access_token;
        state.user = action.payload.user;
        state.submitting = false;
        setToken(action.payload.access_token);
      })
      .addCase(registerThunk.rejected, (state) => {
        state.submitting = false;
      });
  },
});

export const { authLogout, rehydrateAuth } = authSlice.actions;
export default authSlice.reducer;
