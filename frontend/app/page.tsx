'use client';

import { memo, useEffect } from 'react';
import dynamic from 'next/dynamic';
import { useDispatch, useSelector } from 'react-redux';
import type { AppDispatch, RootState } from '@/store';
import { fetchConversationsThunk } from '@/store/slices/chatSlice';
import DecorBackground from '../components/common/DecorBackground';
import Sidebar from '../components/sidebar/Sidebar';
import ChatMain from '../components/chat/ChatMain';

const Toast = dynamic(() => import('../components/common/Toast'), { ssr: false });
const AuthOverlay = dynamic(() => import('../components/auth/AuthOverlay'), {
  ssr: false,
});
const PlanModal = dynamic(() => import('../components/chat/PlanModal'), { ssr: false });

function HomePage() {
  const dispatch = useDispatch<AppDispatch>();
  const token = useSelector((state: RootState) => state.auth.token);
  const user = useSelector((state: RootState) => state.auth.user);

  useEffect(() => {
    if (token && user) {
      dispatch(fetchConversationsThunk());
    }
  }, [token, user, dispatch]);

  return (
    <>
      {}
      <DecorBackground />

      {}
      <div className="relative z-10 mx-auto flex h-screen max-w-[1600px] gap-6 p-6 narrow:flex-col narrow:gap-2.5 narrow:p-2.5">
        <Sidebar />
        <ChatMain />
      </div>

      <AuthOverlay />
      <PlanModal />
      <Toast />
    </>
  );
}

export default memo(HomePage);
