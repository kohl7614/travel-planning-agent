'use client';

import { memo, useEffect, useMemo, useState } from 'react';
import { useSelector } from 'react-redux';
import type { RootState } from '@/store';
import { requestScroll, scrollContainerRef } from '@/store/slices/chatSlice';
import MessageItem from './MessageItem';
import WelcomeScreen from './WelcomeScreen';
import ChatInput from './ChatInput';

function ChatMain() {
  const messages = useSelector((state: RootState) => state.chat.messages);
  const conversations = useSelector((state: RootState) => state.chat.conversations);
  const currentConversationId = useSelector(
    (state: RootState) => state.chat.currentConversationId,
  );
  const isStreaming = useSelector((state: RootState) => state.chat.isStreaming);
  const streamingMessageId = useSelector(
    (state: RootState) => state.chat.streamingMessageId,
  );
  const statusText = useSelector((state: RootState) => state.chat.statusText);

  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const currentTitle = useMemo(() => {
    if (!mounted) return '行程助手';
    if (!currentConversationId) return '行程助手';
    return (
      conversations.find((c) => c.id === currentConversationId)?.title ?? '新行程'
    );
  }, [mounted, currentConversationId, conversations]);

  useEffect(() => {
    requestScroll();
  }, [messages.length, isStreaming]);

  return (
    <main className="glass-card relative flex min-w-0 flex-1 flex-col overflow-hidden rounded-lg">
      {}
      <i
        aria-hidden
        className="fa-solid fa-earth-asia pointer-events-none absolute left-1/2 top-1/2 z-0 -translate-x-1/2 -translate-y-1/2 text-[300px] text-primary opacity-[0.03]"
      />

      {}
      <header className="z-[1] flex items-center justify-between border-b border-black/5 bg-white/90 px-8 py-5 narrow:px-[15px] narrow:py-[15px]">
        <div className="flex items-center gap-4">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-primary text-xl text-accent shadow-icon">
            <i className="fa-solid fa-robot" />
          </div>
          <div>
            <h2 className="font-serif text-xl text-text-serif">{currentTitle}</h2>
            <p className="mt-0.5 text-xs text-text-light">AI Travel Assistant</p>
          </div>
        </div>
        {}
        <div className="flex items-center gap-1.5 rounded-full bg-accent/10 px-3 py-1.5 text-xs font-semibold text-accent">
          <i className="fa-solid fa-location-dot" /> 准备出发
        </div>
      </header>

      {}
      <div
        ref={(el) => {
          scrollContainerRef.current = el;
        }}
        className="thin-scroll z-[1] flex flex-1 flex-col gap-7 overflow-y-auto p-8 narrow:p-4"
      >
        {}
        {!mounted || messages.length === 0 ? (
          <WelcomeScreen />
        ) : (
          messages.map((msg) => {
            const streaming = isStreaming && msg.id === streamingMessageId;
            return (
              <MessageItem
                key={`${msg.id}-${streaming ? 's' : 'd'}`}
                message={msg}
                isStreamingTarget={streaming}
              />
            );
          })
        )}
      </div>

      {}
      {statusText && (
        <div className="flex items-center gap-2 border-t border-black/5 px-6 py-2 text-[13px] text-text-light">
          <i className="fa-solid fa-circle-notch fa-spin text-primary" />
          <span>{statusText}</span>
        </div>
      )}

      {}
      <ChatInput />
    </main>
  );
}

export default memo(ChatMain);
