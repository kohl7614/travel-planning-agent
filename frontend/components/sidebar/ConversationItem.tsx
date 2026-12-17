'use client';

import { memo, useCallback } from 'react';
import type { Conversation } from '@/lib/types';
import { cx, formatTime } from '@/lib/utils';

interface ConversationItemProps {
  conversation: Conversation;
  active: boolean;
  onSelect: (id: string) => void;
}

function ConversationItem({ conversation, active, onSelect }: ConversationItemProps) {
  const handleClick = useCallback(() => {
    onSelect(conversation.id);
  }, [conversation.id, onSelect]);

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={handleClick}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          handleClick();
        }
      }}
      className={cx(
        'cursor-pointer rounded-[6px] bg-white/50 p-3.5 transition-all duration-200 hover:bg-white',
        'border-l-[3px] border-l-transparent',
        active &&
          'border-l-accent bg-white shadow-[0_2px_8px_rgba(0,0,0,0.05)]',
      )}
    >
      {}
      <div className="mb-1 truncate text-sm font-medium text-text-main">
        <i className="fa-solid fa-map-pin mr-1 text-[10px] text-accent" />
        {conversation.title || '未知行程'}
      </div>
      {}
      <div className="flex items-center gap-1 text-[11px] text-text-light">
        <i className="fa-regular fa-clock text-[10px]" />
        {formatTime(conversation.updated_at || conversation.created_at)}
      </div>
    </div>
  );
}

export default memo(ConversationItem);
