'use client';

import {
  memo,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type KeyboardEvent,
} from 'react';
import { useDispatch, useSelector } from 'react-redux';
import type { AppDispatch, RootState } from '@/store';
import { sendMessageThunk } from '@/store/slices/chatSlice';
import { debounce } from '@/lib/utils';

const MAX_HEIGHT = 120;

function ChatInput() {
  const dispatch = useDispatch<AppDispatch>();
  const isLoading = useSelector((state: RootState) => state.chat.isLoading);
  const isStreaming = useSelector((state: RootState) => state.chat.isStreaming);
  const [value, setValue] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const busy = isLoading || isStreaming;

  const resizeTextarea = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
  }, []);
  const resizeDebouncedRef = useRef(debounce(resizeTextarea, 100));

  useEffect(() => {
    resizeDebouncedRef.current();
  }, [value]);

  const handleChange = useCallback((e: ChangeEvent<HTMLTextAreaElement>) => {
    setValue(e.target.value);
  }, []);

  const formGate = useSelector((s: RootState) => s.chat.messages.length === 0);

  const locked = busy || formGate;

  const handleSend = useCallback(() => {
    const trimmed = value.trim();
    if (!trimmed || busy) return;
    if (formGate) return;
    dispatch(sendMessageThunk(trimmed));
    setValue('');
    requestAnimationFrame(() => {
      if (textareaRef.current) textareaRef.current.style.height = 'auto';
    });
  }, [dispatch, busy, value, formGate]);

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handleSend();
      }
    },
    [handleSend],
  );

  const canSend = value.trim().length > 0 && !busy && !formGate;

  return (
    <div className="border-t border-black/5 bg-white/90 p-6 narrow:p-4">
      <div className="flex items-end rounded-xl border border-[#e0e0e0] bg-white p-2 pl-4 shadow-[0_4px_15px_rgba(0,0,0,0.03)] transition-colors duration-300 focus-within:border-primary">
        <textarea
          ref={textareaRef}
          rows={1}
          value={value}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          disabled={locked}
          placeholder={
            formGate
              ? '请先填写上方旅行需求并点击「开始规划」'
              : busy
                ? '正在为您规划行程，请稍候…'
                : '输入目的地，例如：马尔代夫的水上飞机体验...'
          }
          style={{ maxHeight: MAX_HEIGHT }}
          className="flex-1 resize-none border-none bg-transparent py-2.5 font-sans text-[15px] focus:outline-none disabled:cursor-not-allowed disabled:text-text-light"
        />
        <button
          type="button"
          onClick={handleSend}
          disabled={!canSend}
          title="发送"
          className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-primary text-base text-accent transition-all duration-200 hover:bg-primary-light hover:text-white disabled:cursor-not-allowed disabled:bg-[#ccc]"
        >
          <i className="fa-regular fa-paper-plane" />
        </button>
      </div>
    </div>
  );
}

export default memo(ChatInput);
