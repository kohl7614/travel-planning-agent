'use client';

import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { FixedSizeList, type ListChildComponentProps } from 'react-window';
import { useDispatch, useSelector } from 'react-redux';
import type { AppDispatch, RootState } from '@/store';
import {
  createConversationThunk,
  switchConversationThunk,
} from '@/store/slices/chatSlice';
import { logoutThunk } from '@/store/slices/authSlice';
import { showToast } from '@/store/slices/uiSlice';
import type { Conversation } from '@/lib/types';
import ConversationItem from './ConversationItem';

const ROW_HEIGHT = 76;

interface RowData {
  conversations: Conversation[];
  activeId: string | null;
  onSelect: (id: string) => void;
}

function ConversationRow({ index, style, data }: ListChildComponentProps<RowData>) {
  const conv = data.conversations[index];
  return (
    <div style={style} className="px-1">
      <ConversationItem
        conversation={conv}
        active={conv.id === data.activeId}
        onSelect={data.onSelect}
      />
    </div>
  );
}

function Sidebar() {
  const dispatch = useDispatch<AppDispatch>();
  const user = useSelector((state: RootState) => state.auth.user);
  const conversations = useSelector((state: RootState) => state.chat.conversations);
  const currentConversationId = useSelector(
    (state: RootState) => state.chat.currentConversationId,
  );

  const listAreaRef = useRef<HTMLDivElement>(null);
  const [listHeight, setListHeight] = useState(0);

  useEffect(() => {
    const el = listAreaRef.current;
    if (!el) return;
    const update = () => setListHeight(el.clientHeight);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const handleSelect = useCallback(
    (id: string) => {
      dispatch(switchConversationThunk(id));
    },
    [dispatch],
  );

  const handleNewChat = useCallback(() => {
    dispatch(createConversationThunk());
  }, [dispatch]);

  const handleLogout = useCallback(() => {
    dispatch(logoutThunk());
    dispatch(showToast({ message: '已退出旅程' }));
  }, [dispatch]);

  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const avatarText = mounted ? (user?.username || user?.email || 'U')[0].toUpperCase() : 'U';

  const rowData: RowData = {
    conversations,
    activeId: currentConversationId,
    onSelect: handleSelect,
  };

  return (
    <aside className="glass-card flex w-[280px] shrink-0 flex-col rounded-lg narrow:h-auto narrow:w-full narrow:flex-row narrow:items-center narrow:p-2.5">
      {}
      <div className="border-b border-dashed border-black/10 p-8 pb-5 narrow:flex-1 narrow:border-none narrow:p-0">
        <div className="flex items-center gap-2 font-serif text-2xl font-bold tracking-wider text-primary">
          <i className="fa-solid fa-mountain-sun" /> 知行
        </div>

        {}
        <div className="mt-5 flex items-center gap-3 rounded-[8px] border border-[#e0e6e8] bg-[#f0f4f5] p-3 narrow:hidden">
          <div className="flex h-10 w-10 items-center justify-center rounded-full border-2 border-accent bg-primary text-white">
            {avatarText}
          </div>
          <div>
            <h4 className="text-sm text-primary">{mounted ? user?.username || '旅行者' : '旅行者'}</h4>
            <span className="text-[11px] uppercase text-text-light">PASSPORT</span>
          </div>
        </div>
      </div>

      {}
      <button
        onClick={handleNewChat}
        className="mx-6 my-5 flex items-center justify-center gap-2.5 rounded-sm border border-primary bg-transparent p-3 font-semibold text-primary transition-all duration-300 hover:bg-primary hover:text-white narrow:m-0 narrow:w-10 narrow:shrink-0 narrow:border-none narrow:p-2"
        title="规划新行程"
      >
        <i className="fa-solid fa-route" />
        <span className="narrow:hidden">规划新行程</span>
      </button>

      {}
      <div className="flex min-h-0 flex-1 flex-col px-4 narrow:hidden">
        <div className="px-2 pb-2 text-[11px] uppercase tracking-wider text-text-light">
          Travel Logs
        </div>
        <div ref={listAreaRef} className="min-h-0 flex-1">
          {}
          {!mounted || conversations.length === 0 ? (
            <div className="p-5 text-center text-xs text-text-light">
              暂无行程记录
            </div>
          ) : (
            <FixedSizeList
              height={listHeight}
              width="100%"
              itemCount={conversations.length}
              itemSize={ROW_HEIGHT}
              itemData={rowData}
            >
              {ConversationRow}
            </FixedSizeList>
          )}
        </div>
      </div>

      {}
      <button
        onClick={handleLogout}
        className="mx-5 mb-5 mt-auto flex cursor-pointer items-center gap-2 border-none bg-none p-2.5 text-[13px] text-text-light transition-colors hover:text-[#d63031] narrow:hidden"
      >
        <i className="fa-solid fa-power-off" /> 结束本次旅程
      </button>
    </aside>
  );
}

export default memo(Sidebar);
