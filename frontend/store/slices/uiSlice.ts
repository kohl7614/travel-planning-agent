import { createSlice, type PayloadAction } from '@reduxjs/toolkit';
import type { TravelItinerary } from '@/lib/types';

export type ToastType = 'success' | 'error';

export interface ToastStateItem {
  message: string;
  type: ToastType;
  visible: boolean;
}

export interface PlanModalState {
  visible: boolean;
  loading: boolean;
  plan: TravelItinerary | null;
}

export interface UiState {
  toast: ToastStateItem;
  planModal: PlanModalState;
}

const initialState: UiState = {
  toast: { message: '', type: 'success', visible: false },
  planModal: { visible: false, loading: false, plan: null },
};

const uiSlice = createSlice({
  name: 'ui',
  initialState,
  reducers: {
    showToast(
      state,
      action: PayloadAction<{ message: string; type?: ToastType }>,
    ) {
      state.toast = {
        message: action.payload.message,
        type: action.payload.type ?? 'success',
        visible: true,
      };
    },
    hideToast(state) {
      state.toast.visible = false;
    },
    showPlan(state, action: PayloadAction<TravelItinerary>) {
      state.planModal = { visible: true, loading: false, plan: action.payload };
    },
    setPlanLoading(state, action: PayloadAction<boolean>) {
      state.planModal.loading = action.payload;
    },
    hidePlan(state) {
      state.planModal.visible = false;
    },
  },
});

export const { showToast, hideToast, showPlan, setPlanLoading, hidePlan } = uiSlice.actions;
export default uiSlice.reducer;
